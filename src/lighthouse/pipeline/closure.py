"""Closed-job detection (spec 8.1) and board health tracking.

`record_board_result` does NOT call `close_missing`: the pipeline calls `close_missing(db, board_id, now)` for
complete batches only after that batch's jobs were stored (upsert_jobs/touch_seen with the same `now`).
"""

import logging
from datetime import datetime

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from lighthouse.models import AtsBoard, Job
from lighthouse.sources.base import FetchBatch

log = logging.getLogger(__name__)


async def close_missing(db: AsyncSession, board_id: int, fetched_at: datetime) -> int:
    """Close open jobs of a board not seen in the fetch at `fetched_at` (last_seen_at older than it).

    Call only after a complete fetch. A complete 200 with zero jobs therefore closes all the board's open jobs
    (the company has no openings).
    """
    res = await db.execute(
        update(Job)
        .where(Job.ats_board_id == board_id, Job.closed_at.is_(None), Job.last_seen_at < fetched_at)
        .values(closed_at=fetched_at)
    )
    await db.commit()
    return res.rowcount


async def close_board_jobs(db: AsyncSession, board_id: int, now: datetime) -> int:
    """Close every open job of a (deactivated) board. Does not commit."""
    res = await db.execute(
        update(Job).where(Job.ats_board_id == board_id, Job.closed_at.is_(None)).values(closed_at=now)
    )
    return res.rowcount


async def record_board_result(db: AsyncSession, batch: FetchBatch, now: datetime, deactivate_after: int = 3) -> None:
    """Update board health from a batch.

    Success resets failures; only 404/410 count and may deactivate; transient failures change nothing on the board."""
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
    if batch.status not in (404, 410):
        # Transient (5xx, 429, timeout, bad shape): uncertain evidence; neither count nor reset. Rate limits are
        # summarised per source by the pipeline, so they are only logged per board at debug level.
        log.log(
            logging.DEBUG if batch.status == 429 else logging.WARNING,
            "board %s transient failure (status=%s, error=%s)",
            board.id,
            batch.status,
            batch.error,
        )
        return
    board.consecutive_failures += 1
    if board.active and board.consecutive_failures >= deactivate_after:
        board.active = False
        await close_board_jobs(db, board.id, now)  # same transaction as the deactivation
    await db.commit()
