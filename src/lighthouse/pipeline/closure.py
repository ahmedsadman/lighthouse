"""Closed-job detection (spec 8.1) and board health tracking.

`record_board_result` does NOT call `close_missing`: the pipeline calls `close_missing(db, board_id, now)` for
complete batches only after that batch's jobs were stored (upsert_jobs/touch_seen with the same `now`).
"""

from datetime import datetime

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from lighthouse.models import AtsBoard, Job
from lighthouse.sources.base import FetchBatch


async def close_missing(db: AsyncSession, board_id: int, fetched_at: datetime) -> int:
    """Close open jobs of a board not seen in the fetch at `fetched_at` (last_seen_at older than it)."""
    res = await db.execute(
        update(Job)
        .where(Job.ats_board_id == board_id, Job.closed_at.is_(None), Job.last_seen_at < fetched_at)
        .values(closed_at=fetched_at)
    )
    await db.commit()
    return res.rowcount


async def close_board_jobs(db: AsyncSession, board_id: int, now: datetime) -> int:
    """Close every open job of a (deactivated) board."""
    res = await db.execute(
        update(Job).where(Job.ats_board_id == board_id, Job.closed_at.is_(None)).values(closed_at=now)
    )
    await db.commit()
    return res.rowcount


async def record_board_result(db: AsyncSession, batch: FetchBatch, now: datetime, deactivate_after: int = 3) -> None:
    """Update board health from a batch: success resets failures; failure counts and may deactivate the board."""
    if batch.board_id is None:
        return
    board = await db.get(AtsBoard, batch.board_id)
    if board is None:
        return
    if batch.complete:
        board.consecutive_failures = 0
        board.last_fetched_at = now
        if batch.detected_host in ("global", "eu"):
            board.host = batch.detected_host
        await db.commit()
        return
    board.consecutive_failures += 1
    deactivate = board.active and board.consecutive_failures >= deactivate_after
    if deactivate:
        board.active = False
    await db.commit()
    if deactivate:
        await close_board_jobs(db, board.id, now)
