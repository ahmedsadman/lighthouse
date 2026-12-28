from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from lighthouse import worker
from lighthouse.config import Settings
from lighthouse.db import make_session_factory
from lighthouse.models import Run
from lighthouse.worker import SchedulerState, decide

NOW = datetime(2026, 12, 28, 9, 0, tzinfo=UTC)
INTERVAL = timedelta(hours=48)


def state(queued=None, running=None, hb=None, last=None):
    return SchedulerState(queued, running, hb, last)


def test_first_boot_starts_scheduled():
    assert decide(state(), NOW, INTERVAL) == ("start", None, "scheduled")


def test_waits_until_interval():
    last = NOW - INTERVAL + timedelta(minutes=1)
    assert decide(state(last=last), NOW, INTERVAL) == ("wait",)


def test_starts_at_interval():
    assert decide(state(last=NOW - INTERVAL), NOW, INTERVAL) == ("start", None, "scheduled")


def test_long_downtime_starts_exactly_one():
    assert decide(state(last=NOW - INTERVAL * 10), NOW, INTERVAL) == ("start", None, "scheduled")


def test_manual_queued_starts_manual():
    assert decide(state(queued=7, last=NOW), NOW, INTERVAL) == ("start", 7, "manual")


def test_running_fresh_waits_even_if_queued():
    s = state(queued=7, running=3, hb=NOW - timedelta(minutes=1))
    assert decide(s, NOW, INTERVAL) == ("wait",)


def test_stale_running_recovers():
    s = state(queued=7, running=3, hb=NOW - timedelta(minutes=6))
    assert decide(s, NOW, INTERVAL) == ("recover", 3)


async def test_manual_runs_do_not_shift_schedule(session):
    session.add_all(
        [
            Run(trigger="scheduled", status="ok", started_at=NOW - timedelta(days=3)),
            Run(trigger="manual", status="ok", started_at=NOW - timedelta(hours=1)),
        ]
    )
    await session.commit()
    assert (await worker.load_state(session)).last_scheduled_start == NOW - timedelta(days=3)


async def test_load_state_running_and_queued(session):
    session.add_all(
        [
            Run(trigger="manual", status="running", started_at=NOW, heartbeat_at=NOW),
            Run(trigger="manual", status="queued"),
        ]
    )
    await session.commit()
    st = await worker.load_state(session)
    assert st.running_run_id is not None and st.queued_run_id is not None
    assert st.running_heartbeat == NOW


# --- tick ---


@pytest.fixture
def settings():
    return Settings(openrouter_api_key="k", secret_key="s", poll_interval_hours=48)


@pytest.fixture
def calls(monkeypatch):
    seen = []

    async def fake_execute(session_factory, run_id, sources, llm, settings, heartbeat):
        await heartbeat()
        seen.append(run_id)

    monkeypatch.setattr(worker, "execute_run", fake_execute)
    return seen


async def _tick(settings, engine, **kw):
    return await worker.tick(
        settings, make_session_factory(engine), lambda: [], lambda: None, check_migrations=False, **kw
    )


async def test_tick_scheduled_inserts_row_and_executes(engine, settings, fixed_now, calls):
    action = await _tick(settings, engine)
    assert action == ("start", None, "scheduled")
    async with make_session_factory(engine)() as db:
        run = (await db.execute(select(Run))).scalar_one()
    assert calls == [run.id]
    assert run.trigger == "scheduled"
    assert run.heartbeat_at == fixed_now.now


async def test_tick_manual_uses_queued_row(engine, settings, fixed_now, calls):
    async with make_session_factory(engine)() as db:
        db.add_all([Run(trigger="scheduled", status="ok", started_at=fixed_now.now), Run(trigger="manual")])
        await db.commit()
    action = await _tick(settings, engine)
    assert action[0] == "start" and action[2] == "manual"
    assert calls == [action[1]]


async def test_tick_recovers_stale_run(engine, settings, fixed_now, calls):
    async with make_session_factory(engine)() as db:
        db.add(Run(trigger="manual", status="running", started_at=fixed_now.now, heartbeat_at=fixed_now.now))
        await db.commit()
    fixed_now.advance(minutes=10)
    assert (await _tick(settings, engine))[0] == "recover"
    async with make_session_factory(engine)() as db:
        run = (await db.execute(select(Run))).scalar_one()
    assert run.status == "failed"
    assert run.error_summary == "worker restarted during run"
    assert run.finished_at == fixed_now.now
    assert calls == []


async def test_tick_survives_execute_error(engine, settings, fixed_now, monkeypatch):
    async def boom(*a, **k):
        raise RuntimeError("x")

    monkeypatch.setattr(worker, "execute_run", boom)
    assert (await _tick(settings, engine))[0] == "start"


async def test_tick_waits_on_pending_migration(engine, settings, fixed_now, calls, caplog):
    action = await worker.tick(settings, make_session_factory(engine), lambda: [], lambda: None)
    assert action == ("wait",)
    assert calls == []
    assert "Database migration pending" in caplog.text
