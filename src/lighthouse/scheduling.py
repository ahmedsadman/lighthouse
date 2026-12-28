"""Run-schedule queries shared by the API, the worker and admin stats."""

from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from lighthouse.models import Run


async def last_scheduled_start(db: AsyncSession) -> datetime | None:
    """Latest scheduled run's start, or its queue time if it never started (a run that fails before starting
    still counts for the interval, so it is not recreated on every worker tick)."""
    stmt = select(func.max(func.coalesce(Run.started_at, Run.queued_at))).where(Run.trigger == "scheduled")
    return (await db.execute(stmt)).scalar_one()


async def next_run_at(db: AsyncSession, interval: timedelta) -> datetime | None:
    last = await last_scheduled_start(db)
    return last + interval if last else None


async def last_finished_at(db: AsyncSession) -> datetime | None:
    stmt = select(func.max(Run.finished_at)).where(Run.status.in_(("ok", "partial")))
    return (await db.execute(stmt)).scalar_one()
