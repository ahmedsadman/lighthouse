"""DB-driven worker: polls the `runs` table, starts scheduled/manual runs, recovers stale ones (spec 7, 4.4).

The scheduler loop runs in the worker process; each run executes in a fresh child process, so all of a run's memory
goes back to the OS when it ends. The pipeline modules are imported only in the child.

Run with `python -m lighthouse.worker`."""

import asyncio
import logging
import multiprocessing
import os
import signal
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from multiprocessing.context import BaseContext
from multiprocessing.process import BaseProcess
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import func, or_, select, text, update
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from lighthouse import clock
from lighthouse.config import Settings, get_settings
from lighthouse.db import make_engine, make_session_factory
from lighthouse.logging import configure_logging
from lighthouse.models import Run
from lighthouse.scheduling import last_scheduled_start

if TYPE_CHECKING:
    from lighthouse.sources.base import Source

log = logging.getLogger(__name__)

STALE_AFTER = timedelta(minutes=5)
# How long a stopping worker waits for the run process after forwarding SIGTERM before killing it. Below Docker's
# default 10 s stop timeout, so the worker can still record the run as failed before Docker kills the container.
STOP_GRACE_SECONDS = 8.0

# Executes one run (until it ends or `stop` is set). Raising marks a still-queued run failed.
Runner = Callable[[int, asyncio.Event], Awaitable[None]]

Action = (
    tuple[Literal["recover"], int]
    | tuple[Literal["start"], int | None, Literal["manual", "scheduled"]]
    | tuple[Literal["wait"]]
)


@dataclass(frozen=True)
class SchedulerState:
    queued_run_id: int | None
    running_run_id: int | None
    running_heartbeat: datetime | None
    last_scheduled_start: datetime | None
    # Trigger of the latest run when a deploy stopped it (spec 5.2), else None; with the stopped run and its version.
    restart_trigger: Literal["scheduled", "manual"] | None = None
    restart_run_id: int | None = None
    restart_stopped_by: str | None = None


def decide(state: SchedulerState, now: datetime, interval: timedelta, stale_after: timedelta = STALE_AFTER) -> Action:
    if state.running_run_id is not None:
        if state.running_heartbeat is None or now - state.running_heartbeat > stale_after:
            return ("recover", state.running_run_id)
        return ("wait",)
    if state.queued_run_id is not None:
        return ("start", state.queued_run_id, "manual")
    if state.restart_trigger is not None:
        return ("start", None, state.restart_trigger)
    last = state.last_scheduled_start
    if last is None or now >= last + interval:
        return ("start", None, "scheduled")
    return ("wait",)


async def load_state(db: AsyncSession, app_version: str = "") -> SchedulerState:
    """`app_version` is this worker's APP_VERSION: the latest run restarts when a worker of another release stopped
    it (both versions non-empty); a reboot, a restart of the same release or an unversioned local worker does not."""
    running = (
        await db.execute(select(Run).where(Run.status == "running").order_by(Run.id).limit(1))
    ).scalar_one_or_none()
    queued_id = (await db.execute(select(func.min(Run.id)).where(Run.status == "queued"))).scalar_one()
    heartbeat = None
    if running is not None:
        heartbeat = running.heartbeat_at or running.started_at or running.queued_at
    latest = (await db.execute(select(Run).order_by(Run.id.desc()).limit(1))).scalar_one_or_none()
    stopped_by = latest.stopped_by_version if latest is not None else None
    restart = latest if stopped_by and app_version and stopped_by != app_version else None
    return SchedulerState(
        queued_run_id=queued_id,
        running_run_id=running.id if running else None,
        running_heartbeat=heartbeat,
        last_scheduled_start=await last_scheduled_start(db),
        restart_trigger=restart.trigger if restart else None,
        restart_run_id=restart.id if restart else None,
        restart_stopped_by=stopped_by if restart else None,
    )


def alembic_head() -> str | None:
    """Script head revision, or None (logged) when it cannot be determined. Independent of the cwd."""
    ini = Path(os.environ.get("LIGHTHOUSE_ALEMBIC_INI") or Path(__file__).resolve().parents[2] / "alembic.ini")
    try:
        cfg = Config(str(ini))
        cfg.set_main_option("script_location", str(ini.parent / "migrations"))
        return ScriptDirectory.from_config(cfg).get_current_head()
    except Exception:
        log.exception("cannot determine Alembic head from %s; refusing to start runs", ini)
        return None


async def migration_pending(db: AsyncSession, head: str | None) -> bool:
    """True when the DB's Alembic revision differs from `head` (unknown head or missing table: pending)."""
    if head is None:
        return True
    try:
        current = (await db.execute(text("SELECT version_num FROM alembic_version"))).scalar_one_or_none()
    except DBAPIError:
        return True
    return current != head


async def _recover(session_factory: async_sessionmaker[AsyncSession], run_id: int) -> None:
    async with session_factory() as db:
        await db.execute(
            update(Run)
            .where(Run.id == run_id, Run.status == "running")
            .values(status="failed", finished_at=clock.utcnow(), error_summary="worker restarted during run")
        )
        await db.commit()
    log.warning("recovered stale run %d", run_id)


async def _create_run(
    session_factory: async_sessionmaker[AsyncSession], trigger: Literal["scheduled", "manual"]
) -> int | None:
    """Insert a queued run; None when another run is already queued or running (rejected by `ux_runs_one_active`,
    e.g. another worker started one since this worker loaded its state)."""
    async with session_factory() as db:
        run = Run(trigger=trigger, status="queued", queued_at=clock.utcnow())
        db.add(run)
        try:
            await db.commit()
        except IntegrityError as exc:
            await db.rollback()
            if "ux_runs_one_active" not in str(exc.orig):
                raise
            log.info("another run is active; not creating a %s run", trigger)
            return None
        return run.id


async def _fail_if_queued(session_factory: async_sessionmaker[AsyncSession], run_id: int, exc: Exception) -> None:
    """A run that failed before being marked running would otherwise be retried forever."""
    try:
        async with session_factory() as db:
            await db.execute(
                update(Run)
                .where(Run.id == run_id, Run.status == "queued")
                .values(
                    status="failed", finished_at=clock.utcnow(), error_summary=f"{type(exc).__name__}: {exc}"[:1000]
                )
            )
            await db.commit()
    except Exception:
        log.exception("could not mark run %d failed", run_id)


async def _fail_unless_finished(
    session_factory: async_sessionmaker[AsyncSession],
    run_id: int,
    error_summary: str,
    *,
    claim_token: str | None = None,
    stopped_by_version: str | None = None,
) -> None:
    """Mark the run failed unless it already has a final status (the run process writes its own).

    With `claim_token`, a running run is failed only if that token claimed it: during a deploy overlap another
    worker's run process may own it. `stopped_by_version` (non-None) records that a worker shutdown stopped the run."""
    active = Run.status.in_(("queued", "running"))
    if claim_token is not None:
        active = or_(Run.status == "queued", (Run.status == "running") & (Run.claimed_by == claim_token))
    async with session_factory() as db:
        result = await db.execute(
            update(Run)
            .where(Run.id == run_id, active)
            .values(
                status="failed",
                finished_at=clock.utcnow(),
                error_summary=error_summary,
                stopped_by_version=stopped_by_version,
            )
        )
        await db.commit()
    if result.rowcount:
        log.warning("run %d marked failed: %s", run_id, error_summary)


def _heartbeat_for(session_factory: async_sessionmaker[AsyncSession], run_id: int):
    async def beat() -> None:
        async with session_factory() as db:
            await db.execute(update(Run).where(Run.id == run_id).values(heartbeat_at=clock.utcnow()))
            await db.commit()

    return beat


def exit_message(exitcode: int | None, stopped: bool = False) -> str:
    """Why the run process ended without finishing, for the run's `error_summary`."""
    if exitcode is None:
        message = "run process did not exit"
    elif exitcode < 0:
        message = f"run process killed by signal {-exitcode}"
        if -exitcode == signal.SIGKILL and not stopped:
            message += " (out of memory?)"
    else:
        message = f"run process exited with code {exitcode}"
    return f"worker stopped during run ({message})" if stopped else message


class ChildProcessRunner:
    """Runs each pipeline run in a fresh spawned process and waits for it without blocking the event loop.

    A process that exits non-zero or is killed (e.g. by the kernel OOM killer) while its run has no final status gets
    the run marked failed. When `stop` is set, SIGTERM is forwarded to the process, which is killed if still alive
    after `stop_grace` seconds; the run then records `version` (this worker's APP_VERSION) as `stopped_by_version`.
    If the worker itself dies, the run's stale heartbeat is recovered later.

    Each attempt passes the process a fresh claim token; a running run is only failed here if that token claimed it."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        target: Callable[[int, str], None] | None = None,
        context: BaseContext | None = None,
        stop_grace: float = STOP_GRACE_SECONDS,
        poll_seconds: float = 0.5,
        version: str = "",
    ) -> None:
        self._session_factory = session_factory
        self._version = version
        self._target = target or _run_in_child
        self._context = context or multiprocessing.get_context("spawn")
        self._stop_grace = stop_grace
        self._poll = poll_seconds

    async def __call__(self, run_id: int, stop: asyncio.Event) -> None:
        claim_token = uuid.uuid4().hex
        proc = self._context.Process(
            target=self._target, args=(run_id, claim_token), name=f"lighthouse-run-{run_id}", daemon=True
        )
        proc.start()
        log.info("run %d started in process %s", run_id, proc.pid)
        stopped = False
        try:
            while proc.is_alive():
                if stop.is_set():
                    stopped = True
                    await self._terminate(proc, run_id)
                    break
                try:
                    await asyncio.wait_for(stop.wait(), timeout=self._poll)
                except TimeoutError:
                    pass
        finally:
            if proc.is_alive():  # cancelled: do not leave the run process behind
                proc.terminate()
                proc.join(self._stop_grace)
                if proc.is_alive():
                    proc.kill()
                    proc.join(5)
        exitcode = proc.exitcode
        if exitcode is not None:
            proc.close()
        log.info("run %d process exited with code %s", run_id, exitcode)
        if exitcode != 0:
            await _fail_unless_finished(
                self._session_factory,
                run_id,
                exit_message(exitcode, stopped),
                claim_token=claim_token,
                stopped_by_version=self._version if stopped else None,
            )

    async def _terminate(self, proc: BaseProcess, run_id: int) -> None:
        log.warning("stopping: forwarding SIGTERM to run %d (process %s)", run_id, proc.pid)
        proc.terminate()
        if await self._wait_exit(proc, self._stop_grace):
            return
        log.warning("run %d did not stop within %.0f s; killing it", run_id, self._stop_grace)
        proc.kill()
        await self._wait_exit(proc, 5)

    async def _wait_exit(self, proc: BaseProcess, seconds: float) -> bool:
        deadline = time.monotonic() + seconds
        while proc.is_alive():
            if time.monotonic() >= deadline:
                return False
            await asyncio.sleep(min(self._poll, 0.1))
        return True


async def tick(
    settings: Settings,
    session_factory: async_sessionmaker[AsyncSession],
    runner: Runner,
    *,
    stop: asyncio.Event | None = None,
    check_migrations: bool = True,
    migration_head: str | None = None,
    stale_after: timedelta = STALE_AFTER,
) -> Action:
    """One scheduler iteration: load state, decide, act. Returns the action taken."""
    async with session_factory() as db:
        if check_migrations and await migration_pending(db, migration_head):
            log.error("Database migration pending; not starting runs")
            return ("wait",)
        state = await load_state(db, settings.app_version)
    interval = timedelta(hours=settings.poll_interval_hours)
    action = decide(state, clock.utcnow(), interval, stale_after)
    if action[0] == "recover":
        await _recover(session_factory, action[1])
    elif action[0] == "start":
        run_id = action[1]
        if run_id is None:
            if state.restart_trigger is not None:
                log.info("restarting run %d stopped by release %s", state.restart_run_id, state.restart_stopped_by)
            run_id = await _create_run(session_factory, action[2])
            if run_id is None:
                return ("wait",)
        try:
            await runner(run_id, stop or asyncio.Event())
        except Exception as exc:
            log.exception("run %d raised; worker continues", run_id)
            await _fail_if_queued(session_factory, run_id, exc)
    return action


async def run_forever(
    settings: Settings,
    session_factory: async_sessionmaker[AsyncSession],
    poll_seconds: int = 30,
    *,
    runner: Runner | None = None,
    stop: asyncio.Event | None = None,
) -> None:
    """Scheduler loop until `stop` is set. Runs execute in child processes unless another `runner` is given."""
    stop = stop or asyncio.Event()
    runner = runner or ChildProcessRunner(session_factory, version=settings.app_version)
    head = alembic_head()
    while not stop.is_set():
        try:
            await tick(settings, session_factory, runner, stop=stop, migration_head=head)
        except Exception:
            log.exception("scheduler tick failed")
        try:
            await asyncio.wait_for(stop.wait(), timeout=poll_seconds)
        except TimeoutError:
            pass


def default_sources() -> list["Source"]:
    from lighthouse.sources.arbeitnow import ArbeitnowSource
    from lighthouse.sources.ashby import AshbySource
    from lighthouse.sources.greenhouse import GreenhouseSource
    from lighthouse.sources.himalayas import HimalayasSource
    from lighthouse.sources.hn import HNSource
    from lighthouse.sources.lever import LeverSource
    from lighthouse.sources.wwr import WWRSource

    return [
        GreenhouseSource(),
        AshbySource(),
        LeverSource(),
        HimalayasSource(),
        ArbeitnowSource(),
        HNSource(),
        WWRSource(),
    ]


async def run_one(run_id: int, claim_token: str | None = None) -> int:
    """Execute one run with its own settings, engine, LLM client and sources, claiming it with `claim_token`.
    Returns the process exit code.

    SIGTERM cancels the run; the worker that forwarded it then records the run as failed."""
    from lighthouse.pipeline.llm import LLMClient, make_llm_client
    from lighthouse.pipeline.run import execute_run

    settings = get_settings()
    engine = make_engine(settings.database_url)
    session_factory = make_session_factory(engine)
    loop = asyncio.get_running_loop()
    task = asyncio.current_task()
    assert task is not None
    loop.add_signal_handler(signal.SIGTERM, task.cancel)
    http = make_llm_client()  # sources build their own client per run
    try:
        llm = LLMClient(
            settings.openrouter_api_key,
            settings.openrouter_model,
            http,
            reasoning=settings.openrouter_reasoning,
            provider_sort=settings.openrouter_provider_sort,
        )
        try:
            # None: another worker's run process claimed the run first; exit 0 so nobody marks that run failed.
            await execute_run(
                session_factory,
                run_id,
                default_sources(),
                llm,
                settings,
                _heartbeat_for(session_factory, run_id),
                claim_token=claim_token,
            )
        except Exception as exc:  # execute_run logged it and marked a started run failed
            await _fail_if_queued(session_factory, run_id, exc)
            return 1
        return 0
    finally:
        loop.remove_signal_handler(signal.SIGTERM)
        await http.aclose()
        await engine.dispose()


def _run_in_child(run_id: int, claim_token: str) -> None:
    """Entry point of the spawned run process."""
    configure_logging()
    try:
        code = asyncio.run(run_one(run_id, claim_token))
    except (asyncio.CancelledError, KeyboardInterrupt):
        log.warning("run %d stopped", run_id)
        code = 1
    except Exception:
        log.exception("run %d process failed", run_id)
        code = 1
    if code:
        raise SystemExit(code)


async def main() -> None:
    configure_logging()
    settings = get_settings()
    engine = make_engine(settings.database_url)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    try:
        await run_forever(settings, make_session_factory(engine), stop=stop)
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
