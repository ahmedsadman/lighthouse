"""90-day retention purge with tombstones, plus expired-session cleanup."""

import logging
from datetime import datetime, timedelta

from sqlalchemy import delete, func, insert, select
from sqlalchemy.ext.asyncio import AsyncSession

from lighthouse.models import Job, PurgedJob, Session
from lighthouse.pipeline.store import purged_keys

log = logging.getLogger(__name__)

BATCH = 1000


async def purge_old(db: AsyncSession, now: datetime, retention: timedelta) -> int:
    """Delete jobs older than `retention` (by COALESCE(posted_at, first_seen_at)), tombstoning their keys.

    user_jobs rows go via FK cascade. Also deletes expired sessions. Returns the number of purged jobs.
    """
    cutoff = now - retention
    age = func.coalesce(Job.posted_at, Job.first_seen_at)
    total = 0
    while True:
        rows = (
            await db.execute(select(Job.id, Job.source, Job.source_job_id).where(age < cutoff).limit(BATCH))
        ).all()
        if not rows:
            break
        keys = [(s, sid) for _, s, sid in rows]
        existing = await purged_keys(db, keys)
        tombstones = [
            {"source": s, "source_job_id": sid, "purged_at": now} for s, sid in keys if (s, sid) not in existing
        ]
        if tombstones:
            await db.execute(insert(PurgedJob), tombstones)
        await db.execute(delete(Job).where(Job.id.in_([r[0] for r in rows])))
        await db.commit()
        total += len(rows)
    res = await db.execute(delete(Session).where(Session.expires_at < now))
    await db.commit()
    log.info("purged %d jobs and %d expired sessions", total, res.rowcount)
    return total
