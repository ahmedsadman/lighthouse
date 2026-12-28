from datetime import UTC, datetime, timedelta

from lighthouse import scheduling
from lighthouse.models import Run

T0 = datetime(2026, 12, 20, 9, 0, tzinfo=UTC)
INTERVAL = timedelta(hours=48)


async def test_empty_returns_none(session):
    assert await scheduling.last_scheduled_start(session) is None
    assert await scheduling.next_run_at(session, INTERVAL) is None
    assert await scheduling.last_finished_at(session) is None


async def test_last_scheduled_start_ignores_manual_runs(session):
    session.add_all(
        [
            Run(trigger="scheduled", status="ok", queued_at=T0, started_at=T0, finished_at=T0 + timedelta(minutes=5)),
            Run(trigger="scheduled", status="failed", queued_at=T0, started_at=T0 + timedelta(days=2)),
            Run(trigger="manual", status="ok", queued_at=T0, started_at=T0 + timedelta(days=5)),
            Run(trigger="manual", status="failed", queued_at=T0 + timedelta(days=6)),
        ]
    )
    await session.commit()
    assert await scheduling.last_scheduled_start(session) == T0 + timedelta(days=2)
    assert await scheduling.next_run_at(session, INTERVAL) == T0 + timedelta(days=4)


async def test_last_finished_at_only_ok_or_partial(session):
    session.add_all(
        [
            Run(trigger="scheduled", status="ok", started_at=T0, finished_at=T0 + timedelta(hours=1)),
            Run(trigger="manual", status="partial", started_at=T0, finished_at=T0 + timedelta(hours=3)),
            Run(trigger="manual", status="failed", started_at=T0, finished_at=T0 + timedelta(hours=9)),
        ]
    )
    await session.commit()
    assert await scheduling.last_finished_at(session) == T0 + timedelta(hours=3)


async def test_scheduled_run_failed_before_start_counts_from_queued_at(session):
    session.add_all(
        [
            Run(trigger="scheduled", status="ok", queued_at=T0, started_at=T0),
            Run(trigger="scheduled", status="failed", queued_at=T0 + timedelta(days=3), started_at=None),
        ]
    )
    await session.commit()
    assert await scheduling.last_scheduled_start(session) == T0 + timedelta(days=3)
    assert await scheduling.next_run_at(session, INTERVAL) == T0 + timedelta(days=5)
