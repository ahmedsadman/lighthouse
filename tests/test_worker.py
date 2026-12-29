import asyncio
import os
import subprocess
import sys
from pathlib import Path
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


async def test_tick_marks_queued_run_failed_when_execute_raises_early(engine, settings, fixed_now, monkeypatch):
    async def boom(*a, **k):
        raise RuntimeError("early")

    monkeypatch.setattr(worker, "execute_run", boom)
    await _tick(settings, engine)
    async with make_session_factory(engine)() as db:
        run = (await db.execute(select(Run))).scalar_one()
    assert run.status == "failed" and "early" in run.error_summary


async def test_stale_then_scheduled_on_next_tick(engine, settings, fixed_now, calls):
    old = fixed_now.now - timedelta(days=5)
    async with make_session_factory(engine)() as db:
        db.add(Run(trigger="scheduled", status="running", started_at=old, heartbeat_at=old))
        await db.commit()
    assert (await _tick(settings, engine))[0] == "recover"
    assert calls == []
    assert await _tick(settings, engine) == ("start", None, "scheduled")
    assert len(calls) == 1


def test_missing_heartbeat_recovers():
    assert decide(state(running=3), NOW, INTERVAL) == ("recover", 3)


def test_stale_boundary_is_inclusive_of_fresh():
    limit = timedelta(minutes=5)
    assert decide(state(running=3, hb=NOW - limit), NOW, INTERVAL, limit) == ("wait",)
    assert decide(state(running=3, hb=NOW - limit - timedelta(seconds=1)), NOW, INTERVAL, limit) == ("recover", 3)


async def test_run_forever_stops_and_survives_tick_error(engine, settings, monkeypatch):
    n = 0
    stop = asyncio.Event()

    async def flaky(*a, **k):
        nonlocal n
        n += 1
        if n == 2:
            stop.set()
        raise RuntimeError("tick")

    monkeypatch.setattr(worker, "tick", flaky)
    await asyncio.wait_for(
        worker.run_forever(
            settings, make_session_factory(engine), poll_seconds=0,
            sources_factory=lambda: [], llm_factory=lambda: None, stop=stop,
        ),
        5,
    )
    assert n == 2


async def test_migration_pending_against_real_alembic(tmp_path, monkeypatch):
    root = Path(__file__).resolve().parent.parent
    url = f"sqlite+aiosqlite:///{tmp_path / 'mig.db'}"
    other = make_session_factory(worker.make_engine(url))
    head = worker.alembic_head()
    async with other() as db:
        assert await worker.migration_pending(db, head) is True  # no revision
    env = {"DATABASE_URL": url, "PATH": os.environ["PATH"]}
    r = subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=root, env=env,
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    head = worker.alembic_head()
    assert head is not None
    async with other() as db:
        assert await worker.migration_pending(db, head) is False
        assert await worker.migration_pending(db, None) is True


async def test_main_gives_llm_its_own_long_timeout_client(tmp_path, monkeypatch):
    import httpx

    from lighthouse.config import get_settings

    seen = {}

    async def fake_run_forever(settings, session_factory, poll_seconds=30, *, sources_factory, llm_factory,
                               stop=None):
        llm = llm_factory()
        seen["timeout"] = llm._http.timeout
        seen["model"] = llm._model
        seen["routing"] = llm._routing

    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    monkeypatch.setenv("OPENROUTER_REASONING", "Minimal")
    monkeypatch.setenv("OPENROUTER_PROVIDER_SORT", "latency")
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path / 'w.db'}")
    monkeypatch.setattr(worker, "run_forever", fake_run_forever)
    monkeypatch.setattr(worker, "configure_logging", lambda: None)
    get_settings.cache_clear()
    try:
        await worker.main()
    finally:
        get_settings.cache_clear()
    assert seen["timeout"] == httpx.Timeout(120)
    assert seen["routing"] == {"provider": {"require_parameters": True, "sort": "latency"},
                               "reasoning": {"effort": "minimal"}}


async def test_scheduled_run_failing_before_start_is_not_recreated_every_tick(engine, settings, fixed_now,
                                                                             monkeypatch):
    async def boom(*a, **k):
        raise RuntimeError("could not start")

    monkeypatch.setattr(worker, "execute_run", boom)
    assert await _tick(settings, engine) == ("start", None, "scheduled")
    fixed_now.advance(seconds=30)
    assert await _tick(settings, engine) == ("wait",)
    async with make_session_factory(engine)() as db:
        runs = (await db.execute(select(Run))).scalars().all()
    assert [(r.trigger, r.status, r.started_at) for r in runs] == [("scheduled", "failed", None)]
    fixed_now.advance(hours=48)
    assert await _tick(settings, engine) == ("start", None, "scheduled")
