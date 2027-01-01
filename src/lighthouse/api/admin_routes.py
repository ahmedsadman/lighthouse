from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import case, delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from lighthouse import clock, scheduling
from lighthouse.api.source_labels import SOURCE_LABELS
from lighthouse.auth.deps import get_db, get_or_404, require_admin
from lighthouse.models import Job, Run, SearchLocation, SearchTitle, Session, TitleChip, User
from lighthouse.pipeline.boards import board_stats

router = APIRouter(prefix="/api/admin")

ONLINE_WINDOW = timedelta(minutes=7)  # the UI extends the session every 60 s; writes land every ~5 min
STATS_WINDOW = timedelta(days=30)
RUN_ACTIVE = "A run is already queued or running"


@router.get("/users")
async def list_users(db: AsyncSession = Depends(get_db), _: User = Depends(require_admin)):
    titles = select(SearchTitle.user_id, func.count().label("n")).group_by(SearchTitle.user_id).subquery()
    locs = select(SearchLocation.user_id, func.count().label("n")).group_by(SearchLocation.user_id).subquery()
    stmt = (
        select(User, func.coalesce(titles.c.n, 0), func.coalesce(locs.c.n, 0))
        .outerjoin(titles, titles.c.user_id == User.id)
        .outerjoin(locs, locs.c.user_id == User.id)
        .order_by(case((User.status == "pending", 0), else_=1), User.created_at.desc(), User.id.desc())
    )
    cutoff = clock.utcnow() - ONLINE_WINDOW
    return [
        {
            "id": u.id,
            "email": u.email,
            "status": u.status,
            "is_admin": u.is_admin,
            "residence_country": u.residence_country,
            "created_at": u.created_at,
            "last_active_at": u.last_active_at,
            "online": u.last_active_at is not None and u.last_active_at > cutoff,
            "title_count": tc,
            "location_count": lc,
        }
        for u, tc, lc in (await db.execute(stmt)).all()
    ]


def _guard_self(actor: User, target: User) -> None:
    if actor.id == target.id:
        raise HTTPException(status_code=409, detail="You cannot do this to your own account")


@router.post("/users/{user_id}/approve", status_code=204)
async def approve(user_id: int, db: AsyncSession = Depends(get_db), _: User = Depends(require_admin)):
    user = await get_or_404(db, User, user_id, "User not found")
    user.status = "approved"
    user.approved_at = clock.utcnow()
    await db.commit()
    return Response(status_code=204)


async def _deactivate(db: AsyncSession, actor: User, user_id: int, status: str) -> Response:
    user = await get_or_404(db, User, user_id, "User not found")
    _guard_self(actor, user)
    user.status = status
    await db.execute(delete(Session).where(Session.user_id == user.id))
    await db.commit()
    return Response(status_code=204)


@router.post("/users/{user_id}/reject", status_code=204)
async def reject(user_id: int, db: AsyncSession = Depends(get_db), admin: User = Depends(require_admin)):
    return await _deactivate(db, admin, user_id, "rejected")


@router.post("/users/{user_id}/suspend", status_code=204)
async def suspend(user_id: int, db: AsyncSession = Depends(get_db), admin: User = Depends(require_admin)):
    return await _deactivate(db, admin, user_id, "suspended")


@router.post("/users/{user_id}/make-admin", status_code=204)
async def make_admin(user_id: int, db: AsyncSession = Depends(get_db), _: User = Depends(require_admin)):
    user = await get_or_404(db, User, user_id, "User not found")
    user.is_admin = True
    await db.commit()
    return Response(status_code=204)


@router.delete("/users/{user_id}", status_code=204)
async def delete_user(user_id: int, db: AsyncSession = Depends(get_db), admin: User = Depends(require_admin)):
    user = await get_or_404(db, User, user_id, "User not found")
    _guard_self(admin, user)
    await db.delete(user)
    await db.commit()
    return Response(status_code=204)


@router.get("/users/{user_id}/variants")
async def variants(user_id: int, db: AsyncSession = Depends(get_db), _: User = Depends(require_admin)):
    await get_or_404(db, User, user_id, "User not found")
    stmt = (
        select(SearchTitle.id, SearchTitle.title, TitleChip.chip, TitleChip.origin)
        .outerjoin(TitleChip, TitleChip.title_id == SearchTitle.id)
        .where(SearchTitle.user_id == user_id)
        .order_by(SearchTitle.title, SearchTitle.id, TitleChip.chip)
    )
    out: dict[int, dict] = {}
    for title_id, title, chip, origin in (await db.execute(stmt)).all():
        entry = out.setdefault(title_id, {"title_id": title_id, "title": title, "chips": []})
        if chip is not None:
            entry["chips"].append({"chip": chip, "origin": origin})
    return list(out.values())


@router.post("/titles/{title_id}/regenerate", status_code=204)
async def regenerate(title_id: int, db: AsyncSession = Depends(get_db), _: User = Depends(require_admin)):
    await get_or_404(db, SearchTitle, title_id, "Title not found")
    await db.execute(delete(TitleChip).where(TitleChip.title_id == title_id, TitleChip.origin == "llm"))
    await db.commit()
    return Response(status_code=204)


def _run_out(run: Run) -> dict:
    duration = None
    if run.started_at and run.finished_at:
        duration = (run.finished_at - run.started_at).total_seconds()
    return {
        "id": run.id,
        "trigger": run.trigger,
        "status": run.status,
        "queued_at": run.queued_at,
        "started_at": run.started_at,
        "finished_at": run.finished_at,
        "heartbeat_at": run.heartbeat_at,
        "duration_seconds": duration,
        "jobs_fetched": run.jobs_fetched,
        "jobs_classified": run.jobs_classified,
        "tokens_in": run.tokens_in,
        "tokens_out": run.tokens_out,
        "cost_usd": run.cost_usd,
        "details": run.details,
        "error_summary": run.error_summary,
    }


@router.get("/runs")
async def list_runs(limit: int = 20, db: AsyncSession = Depends(get_db), _: User = Depends(require_admin)):
    limit = max(1, min(limit, 200))
    stmt = select(Run).order_by(Run.queued_at.desc(), Run.id.desc()).limit(limit)
    return [_run_out(r) for r in (await db.execute(stmt)).scalars()]


@router.get("/runs/{run_id}")
async def get_run(run_id: int, db: AsyncSession = Depends(get_db), _: User = Depends(require_admin)):
    return _run_out(await get_or_404(db, Run, run_id, "Run not found"))


@router.post("/runs", status_code=201)
async def run_now(db: AsyncSession = Depends(get_db), _: User = Depends(require_admin)):
    busy = await db.execute(select(Run.id).where(Run.status.in_(("queued", "running"))).limit(1))
    if busy.first() is not None:
        raise HTTPException(status_code=409, detail=RUN_ACTIVE)
    run = Run(trigger="manual", status="queued", queued_at=clock.utcnow())
    db.add(run)
    try:
        await db.commit()
    except IntegrityError:  # a worker queued a run since the check (`ux_runs_one_active`)
        await db.rollback()
        raise HTTPException(status_code=409, detail=RUN_ACTIVE) from None
    return {"id": run.id}


@router.get("/stats")
async def stats(request: Request, db: AsyncSession = Depends(get_db), _: User = Depends(require_admin)):
    settings = request.app.state.settings
    hours = settings.poll_interval_hours
    now = clock.utcnow()
    since = now - STATS_WINDOW
    when = func.coalesce(Run.started_at, Run.queued_at)
    spend, runs = (
        await db.execute(select(func.coalesce(func.sum(Run.cost_usd), 0.0), func.count()).where(when >= since))
    ).one()
    jobs = (await db.execute(select(func.count()).select_from(Job))).scalar_one()
    return {
        "next_run_at": await scheduling.next_run_at(db, timedelta(hours=hours)),
        "interval_hours": hours,
        "spend_30d_usd": spend,
        "runs_30d": runs,
        "jobs_stored": jobs,
        "boards": await board_stats(db, now, settings.ats_dataset_url),
        "source_labels": SOURCE_LABELS,
    }
