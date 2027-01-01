import asyncio
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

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
    running = Run(trigger="manual", status="running", started_at=NOW, heartbeat_at=NOW)
    session.add(running)
    await session.commit()
    st = await worker.load_state(session)
    assert (st.running_run_id, st.queued_run_id, st.running_heartbeat) == (running.id, None, NOW)
    running.status = "ok"  # at most one run is queued or running at a time
    queued = Run(trigger="manual", status="queued")
    session.add(queued)
    await session.commit()
    st = await worker.load_state(session)
    assert (st.running_run_id, st.queued_run_id, st.running_heartbeat) == (None, queued.id, None)


# --- tick ---


@pytest.fixture
def settings():
    return Settings(openrouter_api_key="k", secret_key="s", poll_interval_hours=48)


class FakeRunner:
    """Runs "runs" in-process: beats once and records the run id (or raises `error`)."""

    def __init__(self, engine, error=None):
        self.engine, self.error, self.calls = engine, error, []

    async def __call__(self, run_id, stop):
        if self.error is not None:
            raise self.error
        await worker._heartbeat_for(make_session_factory(self.engine), run_id)()
        self.calls.append(run_id)


@pytest.fixture
def runner(engine):
    return FakeRunner(engine)


async def _tick(settings, engine, runner, **kw):
    return await worker.tick(settings, make_session_factory(engine), runner, check_migrations=False, **kw)


async def test_tick_scheduled_inserts_row_and_executes(engine, settings, fixed_now, runner):
    action = await _tick(settings, engine, runner)
    assert action == ("start", None, "scheduled")
    async with make_session_factory(engine)() as db:
        run = (await db.execute(select(Run))).scalar_one()
    assert runner.calls == [run.id]
    assert run.trigger == "scheduled"
    assert run.heartbeat_at == fixed_now.now


async def test_tick_manual_uses_queued_row(engine, settings, fixed_now, runner):
    async with make_session_factory(engine)() as db:
        db.add_all([Run(trigger="scheduled", status="ok", started_at=fixed_now.now), Run(trigger="manual")])
        await db.commit()
    action = await _tick(settings, engine, runner)
    assert action[0] == "start" and action[2] == "manual"
    assert runner.calls == [action[1]]


async def test_tick_waits_when_another_worker_created_the_run(engine, settings, fixed_now, runner, monkeypatch):
    """Two workers overlap during a deploy: this one read an idle, due schedule just before the other started a run."""
    async with make_session_factory(engine)() as db:
        db.add(Run(trigger="scheduled", status="running", started_at=fixed_now.now, heartbeat_at=fixed_now.now))
        await db.commit()

    async def idle_and_due(db):
        return SchedulerState(None, None, None, None)

    monkeypatch.setattr(worker, "load_state", idle_and_due)
    assert await _tick(settings, engine, runner) == ("wait",)
    assert runner.calls == []
    async with make_session_factory(engine)() as db:
        runs = (await db.execute(select(Run))).scalars().all()
    assert [(r.trigger, r.status) for r in runs] == [("scheduled", "running")]


@pytest.mark.parametrize("trigger", ["scheduled", "manual"])
async def test_create_run_inserts_a_queued_run_with_the_trigger(engine, fixed_now, trigger):
    sf = make_session_factory(engine)
    run_id = await worker._create_run(sf, trigger)
    async with sf() as db:
        run = await db.get(Run, run_id)
    assert (run.trigger, run.status, run.queued_at) == (trigger, "queued", fixed_now.now)
    assert await worker._create_run(sf, trigger) is None  # the index rejects a second active run


async def test_create_run_reraises_other_integrity_errors(engine, fixed_now):
    with pytest.raises(IntegrityError, match="ck_runs_trigger"):
        await worker._create_run(make_session_factory(engine), "bogus")


async def test_tick_passes_stop_to_runner(engine, settings, fixed_now):
    seen = []

    async def runner(run_id, stop):
        seen.append(stop)

    stop = asyncio.Event()
    await _tick(settings, engine, runner, stop=stop)
    assert seen == [stop]


async def test_tick_recovers_stale_run(engine, settings, fixed_now, runner):
    async with make_session_factory(engine)() as db:
        db.add(Run(trigger="manual", status="running", started_at=fixed_now.now, heartbeat_at=fixed_now.now))
        await db.commit()
    fixed_now.advance(minutes=10)
    assert (await _tick(settings, engine, runner))[0] == "recover"
    async with make_session_factory(engine)() as db:
        run = (await db.execute(select(Run))).scalar_one()
    assert run.status == "failed"
    assert run.error_summary == "worker restarted during run"
    assert run.finished_at == fixed_now.now
    assert runner.calls == []


async def test_tick_survives_execute_error(engine, settings, fixed_now):
    assert (await _tick(settings, engine, FakeRunner(engine, RuntimeError("x"))))[0] == "start"


async def test_tick_waits_on_pending_migration(engine, settings, fixed_now, runner, caplog):
    action = await worker.tick(settings, make_session_factory(engine), runner)
    assert action == ("wait",)
    assert runner.calls == []
    assert "Database migration pending" in caplog.text


async def test_tick_marks_queued_run_failed_when_execute_raises_early(engine, settings, fixed_now):
    await _tick(settings, engine, FakeRunner(engine, RuntimeError("early")))
    async with make_session_factory(engine)() as db:
        run = (await db.execute(select(Run))).scalar_one()
    assert run.status == "failed" and "early" in run.error_summary


async def test_stale_then_scheduled_on_next_tick(engine, settings, fixed_now, runner):
    old = fixed_now.now - timedelta(days=5)
    async with make_session_factory(engine)() as db:
        db.add(Run(trigger="scheduled", status="running", started_at=old, heartbeat_at=old))
        await db.commit()
    assert (await _tick(settings, engine, runner))[0] == "recover"
    assert runner.calls == []
    assert await _tick(settings, engine, runner) == ("start", None, "scheduled")
    assert len(runner.calls) == 1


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
            settings, make_session_factory(engine), poll_seconds=0, runner=FakeRunner(engine), stop=stop
        ),
        5,
    )
    assert n == 2


async def test_run_forever_runs_in_child_processes_by_default(engine, settings, monkeypatch):
    seen = []
    stop = asyncio.Event()

    async def fake_tick(settings, session_factory, runner, **kw):
        seen.append((runner, kw["stop"]))
        stop.set()

    monkeypatch.setattr(worker, "tick", fake_tick)
    await asyncio.wait_for(worker.run_forever(settings, make_session_factory(engine), poll_seconds=0, stop=stop), 5)
    [(runner, passed_stop)] = seen
    assert isinstance(runner, worker.ChildProcessRunner) and passed_stop is stop


async def test_migration_pending_against_real_alembic(tmp_path, monkeypatch):
    root = Path(__file__).resolve().parent.parent
    url = f"sqlite+aiosqlite:///{tmp_path / 'mig.db'}"
    other = make_session_factory(worker.make_engine(url))
    head = worker.alembic_head()
    async with other() as db:
        assert await worker.migration_pending(db, head) is True  # no revision
    env = {"DATABASE_URL": url, "PATH": os.environ["PATH"]}
    r = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"], cwd=root, env=env, capture_output=True, text=True
    )
    assert r.returncode == 0, r.stderr
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    head = worker.alembic_head()
    assert head is not None
    async with other() as db:
        assert await worker.migration_pending(db, head) is False
        assert await worker.migration_pending(db, None) is True


async def test_main_runs_the_scheduler_with_the_default_runner(tmp_path, monkeypatch):
    from lighthouse.config import get_settings

    seen = {}

    async def fake_run_forever(settings, session_factory, poll_seconds=30, *, runner=None, stop=None):
        seen.update(runner=runner, stop=stop)

    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path / 'w.db'}")
    monkeypatch.setattr(worker, "run_forever", fake_run_forever)
    monkeypatch.setattr(worker, "configure_logging", lambda: None)
    get_settings.cache_clear()
    try:
        await worker.main()
    finally:
        get_settings.cache_clear()
    assert seen["runner"] is None and isinstance(seen["stop"], asyncio.Event)


async def test_scheduled_run_failing_before_start_is_not_recreated_every_tick(engine, settings, fixed_now):
    runner = FakeRunner(engine, RuntimeError("could not start"))
    assert await _tick(settings, engine, runner) == ("start", None, "scheduled")
    fixed_now.advance(seconds=30)
    assert await _tick(settings, engine, runner) == ("wait",)
    async with make_session_factory(engine)() as db:
        runs = (await db.execute(select(Run))).scalars().all()
    assert [(r.trigger, r.status, r.started_at) for r in runs] == [("scheduled", "failed", None)]
    fixed_now.advance(hours=48)
    assert await _tick(settings, engine, runner) == ("start", None, "scheduled")


# --- run process ---


@pytest.fixture
def child_env(tmp_path, monkeypatch):
    """Settings for `run_one`, pointing at the `engine` fixture's database."""
    from lighthouse.config import get_settings

    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path / 'test.db'}")
    get_settings.cache_clear()
    yield monkeypatch
    get_settings.cache_clear()


async def test_run_one_gives_llm_its_own_long_timeout_client(engine, child_env):
    import httpx

    from lighthouse.pipeline import run as run_module

    seen = {}

    async def fake_execute(session_factory, run_id, sources, llm, settings, heartbeat):
        seen.update(
            run_id=run_id, timeout=llm._http.timeout, routing=llm._routing, sources=[type(s).__name__ for s in sources]
        )

    child_env.setenv("OPENROUTER_REASONING", "Minimal")
    child_env.setenv("OPENROUTER_PROVIDER_SORT", "latency")
    child_env.setattr(run_module, "execute_run", fake_execute)
    assert await worker.run_one(7) == 0
    assert seen["run_id"] == 7
    assert seen["timeout"] == httpx.Timeout(120)
    assert seen["routing"] == {
        "provider": {"require_parameters": True, "sort": "latency"},
        "reasoning": {"effort": "minimal"},
    }
    assert seen["sources"] == [
        "GreenhouseSource",
        "AshbySource",
        "LeverSource",
        "HimalayasSource",
        "ArbeitnowSource",
        "HNSource",
        "WWRSource",
    ]


async def test_run_one_marks_queued_run_failed_and_exits_non_zero(engine, child_env, fixed_now):
    from lighthouse.pipeline import run as run_module

    async def boom(*a, **k):
        raise RuntimeError("early")

    async with make_session_factory(engine)() as db:
        run = Run(trigger="manual", status="queued")
        db.add(run)
        await db.commit()
    child_env.setattr(run_module, "execute_run", boom)
    assert await worker.run_one(run.id) == 1
    async with make_session_factory(engine)() as db:
        run = await db.get(Run, run.id)
    assert (run.status, run.error_summary) == ("failed", "RuntimeError: early")


async def test_run_one_exits_zero_for_a_run_claimed_elsewhere(engine, child_env, fixed_now):
    """Another worker's run process owns the run: exit 0, so the worker does not mark that run failed."""
    t0 = fixed_now.now
    async with make_session_factory(engine)() as db:
        run = Run(trigger="manual", status="running", started_at=t0, heartbeat_at=t0)
        db.add(run)
        await db.commit()
    fixed_now.advance(minutes=1)
    assert await worker.run_one(run.id) == 0
    async with make_session_factory(engine)() as db:
        run = await db.get(Run, run.id)
    assert (run.status, run.started_at, run.heartbeat_at, run.finished_at) == ("running", t0, t0, None)


class FakeProcess:
    """Stands in for a spawned process. Exits on `start` (with `exitcode`), on `terminate` (-15) or on `kill` (-9)."""

    def __init__(self, target, args, daemon, exitcode, exits_on):
        self.target, self.args, self.daemon = target, args, daemon
        self._code, self._exits_on = exitcode, exits_on
        self.exitcode, self.pid, self.events = None, 4242, []

    def _event(self, name, exitcode):
        self.events.append(name)
        if name in (self._exits_on, "kill"):
            self.exitcode = exitcode

    def start(self):
        self._event("start", self._code)

    def terminate(self):
        self._event("terminate", -15)

    def kill(self):
        self._event("kill", -9)

    def is_alive(self):
        return self.exitcode is None

    def join(self, timeout=None):
        pass

    def close(self):
        self.events.append("close")


class FakeContext:
    def __init__(self, exitcode=0, exits_on="start"):
        self.exitcode, self.exits_on, self.procs = exitcode, exits_on, []

    def Process(self, target, args, name, daemon):
        self.procs.append(FakeProcess(target, args, daemon, self.exitcode, self.exits_on))
        return self.procs[-1]


async def _run_child(engine, status, make_runner, stop=None, error_summary=None):
    sf = make_session_factory(engine)
    async with sf() as db:
        run = Run(trigger="manual", status=status, error_summary=error_summary)
        db.add(run)
        await db.commit()
    await asyncio.wait_for(make_runner(sf)(run.id, stop or asyncio.Event()), 30)
    async with sf() as db:
        return await db.get(Run, run.id)


def _fake_runner(ctx, **kw):
    return lambda sf: worker.ChildProcessRunner(sf, context=ctx, poll_seconds=0.01, **kw)


@pytest.mark.parametrize("status", ["ok", "running"])
async def test_child_exit_zero_leaves_the_run_status(engine, fixed_now, status):
    ctx = FakeContext(exitcode=0)
    run = await _run_child(engine, status, _fake_runner(ctx))
    assert (run.status, run.error_summary, run.finished_at) == (status, None, None)
    [proc] = ctx.procs
    assert proc.target is worker._run_in_child and proc.args == (run.id,) and proc.daemon
    assert proc.events == ["start", "close"]


@pytest.mark.parametrize(
    ("exitcode", "status", "message"),
    [
        (2, "running", "run process exited with code 2"),
        (-9, "running", "run process killed by signal 9 (out of memory?)"),
        (-11, "queued", "run process killed by signal 11"),
    ],
)
async def test_child_failure_marks_unfinished_run_failed(engine, fixed_now, exitcode, status, message):
    run = await _run_child(engine, status, _fake_runner(FakeContext(exitcode=exitcode)))
    assert (run.status, run.error_summary, run.finished_at) == ("failed", message, fixed_now.now)


@pytest.mark.parametrize("status", ["ok", "partial", "failed"])
async def test_child_failure_keeps_the_final_status_the_child_wrote(engine, fixed_now, status):
    run = await _run_child(engine, status, _fake_runner(FakeContext(exitcode=1)), error_summary="own")
    assert (run.status, run.error_summary, run.finished_at) == (status, "own", None)


async def test_stop_forwards_sigterm_to_the_child(engine, fixed_now):
    ctx = FakeContext(exits_on="terminate")
    stop = asyncio.Event()
    asyncio.get_running_loop().call_later(0.05, stop.set)
    run = await _run_child(engine, "running", _fake_runner(ctx), stop=stop)
    assert ctx.procs[0].events == ["start", "terminate", "close"]
    assert run.status == "failed"
    assert run.error_summary == "worker stopped during run (run process killed by signal 15)"


async def test_stop_kills_a_child_that_ignores_sigterm(engine, fixed_now):
    ctx = FakeContext(exits_on="never")
    stop = asyncio.Event()
    stop.set()
    run = await _run_child(engine, "running", _fake_runner(ctx, stop_grace=0.05), stop=stop)
    assert ctx.procs[0].events == ["start", "terminate", "kill", "close"]
    assert run.error_summary == "worker stopped during run (run process killed by signal 9)"


def _exit_with_code_3(run_id):
    """Fake run process target: no settings, no network."""
    raise SystemExit(3)


async def test_real_child_process_exit_code_marks_the_run_failed(engine, fixed_now):
    run = await _run_child(
        engine,
        "running",
        lambda sf: worker.ChildProcessRunner(sf, target=_exit_with_code_3, poll_seconds=0.05),
    )
    assert (run.status, run.error_summary) == ("failed", "run process exited with code 3")
