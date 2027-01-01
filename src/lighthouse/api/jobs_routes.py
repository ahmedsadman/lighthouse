from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import String, and_, cast, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer

from lighthouse import clock
from lighthouse.api.schemas import JobDetail, JobEvidence, JobIdsIn, JobIdsOut, JobPlace, JobRow, JobsOut
from lighthouse.auth.deps import get_db, get_or_404, require_active
from lighthouse.matching import geo
from lighthouse.models import Job, Run, SearchLocation, User, UserJob
from lighthouse.sources.base import ARBEITNOW_VISA_TAG

router = APIRouter(prefix="/api/jobs")

SOURCE_LABELS = {
    "greenhouse": "Greenhouse",
    "ashby": "Ashby",
    "lever": "Lever",
    "hn": "HN Hiring",
    "wwr": "We Work Remotely",
    "remoteok": "RemoteOK",
    "remotive": "Remotive",
    "himalayas": "Himalayas",
    "arbeitnow": "Arbeitnow",
    "jobicy": "Jobicy",
}


Targets = list[tuple[str, str | None]]


def _places(job: Job) -> list[dict]:
    """Structured locations with a trimmed city and an uppercase ISO-2 country; empty entries dropped."""
    places = []
    for loc in job.locations or []:
        if not isinstance(loc, dict):
            continue
        city = (loc.get("city") or "").strip() or None
        country = geo.norm_country(loc.get("country")) or None
        if city or country:
            places.append({"city": city, "country": country})
    return places


def _place(places: list[dict], targets: Targets) -> dict | None:
    """The location to show: the first one inside the user's targets, else the first one."""
    for p in places:
        for country, city in targets:
            if p["country"] == country and (city is None or p["city"] is None or geo.same_city(city, p["city"])):
                return p
    return places[0] if places else None


def _location(place: dict | None, job: Job) -> str:
    if place is None:
        return job.location_raw or ""
    return ", ".join(part for part in (place["city"], place["country"]) if part)


def _badge(job: Job, uj: UserJob) -> str:
    if uj.match_kind == "relocation":
        if job.visa_sponsorship == "yes" or ARBEITNOW_VISA_TAG in (job.source_tags or []):
            return "relocation_visa"
        return "relocation"
    return uj.remote_label or "unspecified"


def _is_new(uj: UserJob, latest_run_id: int | None) -> bool:
    return latest_run_id is not None and uj.run_id == latest_run_id and uj.viewed_at is None


def _row(job: Job, uj: UserJob, latest_run_id: int | None, targets: Targets) -> JobRow:
    titles = job.titles or []
    places = _places(job)
    place = _place(places, targets)
    return JobRow(
        id=job.id,
        url=job.url,
        posted_at=job.posted_at or job.first_seen_at,  # same date the table sorts by; approx flags the fallback
        posted_at_approx=job.posted_at_approx,
        title=titles[0] if titles else job.title_raw,
        extra_roles=max(len(titles) - 1, 0),
        company=job.company or job.company_raw or "",
        location=_location(place, job),
        match_kind=uj.match_kind,
        badge=_badge(job, uj),
        remote_label=uj.remote_label,
        requirements=job.requirements or [],
        yoe_min=job.yoe_min,
        yoe_max=job.yoe_max,
        source=job.source,
        source_label=SOURCE_LABELS.get(job.source, job.source),
        viewed=uj.viewed_at is not None,
        closed=job.closed_at is not None,
        new=_is_new(uj, latest_run_id),
        place=JobPlace(**place) if place else None,
        locations_count=len(places),
        work_mode=job.work_mode,
        remote_scope_type=job.remote_scope_type,
        remote_scope_count=len(job.remote_scope_values or []),
    )


async def _latest_run(db: AsyncSession) -> tuple[int, datetime] | None:
    """The run whose matches count as new: the latest finished ok/partial run."""
    row = (
        await db.execute(
            select(Run.id, Run.finished_at)
            .where(Run.status.in_(("ok", "partial")), Run.finished_at.is_not(None))
            .order_by(Run.finished_at.desc(), Run.id.desc())
            .limit(1)
        )
    ).first()
    return (row[0], row[1]) if row else None


def _like(q: str) -> str:
    escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _filters(user: User, kind: str, q: str) -> list:
    """Conditions on Job joined with UserJob shared by the list, its counts and the bulk actions."""
    conds = [UserJob.user_id == user.id]
    if kind != "all":
        conds.append(UserJob.match_kind == kind)
    if user.min_yoe is not None:
        conds.append(
            or_(
                func.coalesce(Job.yoe_max, Job.yoe_min) >= user.min_yoe,
                and_(Job.yoe_min.is_(None), Job.yoe_max.is_(None)),
            )
        )
    q = q.strip()
    if q:
        pattern = _like(q)
        conds.append(
            or_(
                *(
                    col.ilike(pattern, escape="\\")
                    for col in (Job.title_raw, cast(Job.titles, String), Job.company, Job.company_raw)
                )
            )
        )
    return conds


async def _targets(db: AsyncSession, user: User) -> Targets:
    stmt = select(SearchLocation.country, SearchLocation.city).where(SearchLocation.user_id == user.id)
    rows = (await db.execute(stmt)).all()
    return [(geo.norm_country(country), (city or "").strip() or None) for country, city in rows]


def _count(conds: list):
    return select(func.count()).select_from(UserJob).join(Job, UserJob.job_id == Job.id).where(*conds)


Search = Annotated[str, Query(max_length=200)]


@router.get("", response_model=JobsOut)
async def list_jobs(
    kind: Literal["all", "relocation", "remote"] = "all",
    hide_viewed: bool = False,
    q: Search = "",
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    user: User = Depends(require_active),
    db: AsyncSession = Depends(get_db),
) -> JobsOut:
    if user.status == "pending":
        return JobsOut(items=[], total=0)

    base = _filters(user, kind, q)
    conds = [*base, UserJob.viewed_at.is_(None)] if hide_viewed else base
    total = (await db.execute(_count(conds))).scalar_one()
    rows = (
        await db.execute(
            select(Job, UserJob)
            .join(UserJob, UserJob.job_id == Job.id)
            .where(*conds)
            .options(defer(Job.description_z))  # the list never shows descriptions
            .order_by(func.coalesce(Job.posted_at, Job.first_seen_at).desc(), Job.id.desc())
            .limit(limit)
            .offset(offset)
        )
    ).all()
    latest = await _latest_run(db)
    latest_run_id = latest[0] if latest else None
    new_count = 0
    if latest:
        new_count = (
            await db.execute(_count([*base, UserJob.run_id == latest[0], UserJob.viewed_at.is_(None)]))
        ).scalar_one()
    targets = await _targets(db, user)
    return JobsOut(
        items=[_row(j, uj, latest_run_id, targets) for j, uj in rows],
        total=total,
        new_count=new_count,
        new_since=latest[1] if latest else None,
    )


@router.get("/{job_id}", response_model=JobDetail)
async def job_detail(
    job_id: int, user: User = Depends(require_active), db: AsyncSession = Depends(get_db)
) -> JobDetail:
    uj = await get_or_404(db, UserJob, (user.id, job_id), "Job not found")
    job = await get_or_404(db, Job, job_id, "Job not found")
    latest = await _latest_run(db)
    evidence = job.evidence if isinstance(job.evidence, dict) else {}
    return JobDetail(
        id=job.id,
        url=job.url,
        titles=job.titles or [job.title_raw],
        company=job.company or job.company_raw or "",
        locations=[JobPlace(**p) for p in _places(job)],
        location_raw=job.location_raw,
        work_mode=job.work_mode,
        remote_scope_type=job.remote_scope_type,
        remote_scope_values=job.remote_scope_values or [],
        evidence=JobEvidence(relocation=evidence.get("relocation"), visa=evidence.get("visa")),
        visa_sponsorship=job.visa_sponsorship,
        relocation_support=job.relocation_support,
        requirements=job.requirements or [],
        yoe_min=job.yoe_min,
        yoe_max=job.yoe_max,
        source=job.source,
        source_label=SOURCE_LABELS.get(job.source, job.source),
        posted_at=job.posted_at or job.first_seen_at,
        posted_at_approx=job.posted_at_approx,
        match_kind=uj.match_kind,
        badge=_badge(job, uj),
        remote_label=uj.remote_label,
        viewed=uj.viewed_at is not None,
        closed=job.closed_at is not None,
        new=_is_new(uj, latest[0] if latest else None),
    )


@router.post("/view-new", response_model=JobIdsOut)
async def view_new(
    kind: Literal["all", "relocation", "remote"] = "all",
    q: Search = "",
    user: User = Depends(require_active),
    db: AsyncSession = Depends(get_db),
) -> JobIdsOut:
    """Mark every new job under the same filters as the list seen; returns their ids (for an undo)."""
    latest = await _latest_run(db)
    if latest is None or user.status == "pending":
        return JobIdsOut(job_ids=[])
    conds = [*_filters(user, kind, q), UserJob.run_id == latest[0], UserJob.viewed_at.is_(None)]
    stmt = select(UserJob.job_id).join(Job, UserJob.job_id == Job.id).where(*conds).order_by(UserJob.job_id)
    job_ids = list((await db.execute(stmt)).scalars().all())
    if job_ids:
        await db.execute(
            update(UserJob)
            .where(UserJob.user_id == user.id, UserJob.job_id.in_(job_ids))
            .values(viewed_at=clock.utcnow())
        )
        await db.commit()
    return JobIdsOut(job_ids=job_ids)


@router.post("/unview", status_code=204)
async def unview_many(
    body: JobIdsIn, user: User = Depends(require_active), db: AsyncSession = Depends(get_db)
) -> Response:
    """Mark the given jobs of the user's list unseen (undo of view-new); unknown ids are ignored."""
    if body.job_ids:
        await db.execute(
            update(UserJob).where(UserJob.user_id == user.id, UserJob.job_id.in_(body.job_ids)).values(viewed_at=None)
        )
        await db.commit()
    return Response(status_code=204)


async def _set_viewed(db: AsyncSession, user: User, job_id: int, viewed: bool) -> Response:
    uj = await get_or_404(db, UserJob, (user.id, job_id), "Job not found")
    if viewed and uj.viewed_at is None:
        uj.viewed_at = clock.utcnow()
        await db.commit()
    elif not viewed and uj.viewed_at is not None:
        uj.viewed_at = None
        await db.commit()
    return Response(status_code=204)


@router.post("/{job_id}/view", status_code=204)
async def mark_viewed(
    job_id: int, user: User = Depends(require_active), db: AsyncSession = Depends(get_db)
) -> Response:
    return await _set_viewed(db, user, job_id, True)


@router.delete("/{job_id}/view", status_code=204)
async def unmark_viewed(
    job_id: int, user: User = Depends(require_active), db: AsyncSession = Depends(get_db)
) -> Response:
    return await _set_viewed(db, user, job_id, False)
