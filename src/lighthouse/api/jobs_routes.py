from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer

from lighthouse import clock
from lighthouse.api.schemas import JobRow, JobsOut
from lighthouse.auth.deps import get_db, require_active
from lighthouse.models import Job, Run, User, UserJob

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


def _location(job: Job) -> str:
    for loc in job.locations or []:
        country = (loc.get("country") or "").strip()
        city = (loc.get("city") or "").strip()
        if city and country:
            return f"{city}, {country}"
        if city or country:
            return city or country
    return job.location_raw or ""


def _badge(job: Job, uj: UserJob) -> str:
    if uj.match_kind == "relocation":
        if job.visa_sponsorship == "yes" or "arbeitnow_visa" in (job.source_tags or []):
            return "relocation_visa"
        return "relocation"
    return uj.remote_label or "unspecified"


def _row(job: Job, uj: UserJob, latest_run_id: int | None) -> JobRow:
    titles = job.titles or []
    viewed = uj.viewed_at is not None
    return JobRow(
        id=job.id,
        url=job.url,
        posted_at=job.posted_at or job.first_seen_at,  # same date the table sorts by; approx flags the fallback
        posted_at_approx=job.posted_at_approx,
        title=titles[0] if titles else job.title_raw,
        extra_roles=max(len(titles) - 1, 0),
        company=job.company or job.company_raw or "",
        location=_location(job),
        match_kind=uj.match_kind,
        badge=_badge(job, uj),
        remote_label=uj.remote_label,
        requirements=job.requirements or [],
        yoe_min=job.yoe_min,
        yoe_max=job.yoe_max,
        source=job.source,
        source_label=SOURCE_LABELS.get(job.source, job.source),
        viewed=viewed,
        closed=job.closed_at is not None,
        new=latest_run_id is not None and uj.run_id == latest_run_id and not viewed,
    )


@router.get("", response_model=JobsOut)
async def list_jobs(
    kind: Literal["all", "relocation", "remote"] = "all",
    hide_viewed: bool = False,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    user: User = Depends(require_active),
    db: AsyncSession = Depends(get_db),
) -> JobsOut:
    if user.status == "pending":
        return JobsOut(items=[], total=0)

    conds = [UserJob.user_id == user.id]
    if kind != "all":
        conds.append(UserJob.match_kind == kind)
    if hide_viewed:
        conds.append(UserJob.viewed_at.is_(None))
    if user.min_yoe is not None:
        conds.append(
            or_(
                func.coalesce(Job.yoe_max, Job.yoe_min) >= user.min_yoe,
                and_(Job.yoe_min.is_(None), Job.yoe_max.is_(None)),
            )
        )

    total = (
        await db.execute(select(func.count()).select_from(UserJob).join(Job, UserJob.job_id == Job.id).where(*conds))
    ).scalar_one()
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
    latest_run_id = (
        await db.execute(
            select(Run.id)
            .where(Run.status.in_(("ok", "partial")), Run.finished_at.is_not(None))
            .order_by(Run.finished_at.desc(), Run.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    return JobsOut(items=[_row(j, uj, latest_run_id) for j, uj in rows], total=total)


async def _set_viewed(db: AsyncSession, user: User, job_id: int, viewed: bool) -> Response:
    uj = await db.get(UserJob, (user.id, job_id))
    if uj is None:
        raise HTTPException(status_code=404, detail="Job not found")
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
