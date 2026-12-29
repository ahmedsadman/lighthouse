"""DB-driven worker: polls the `runs` table, starts scheduled/manual runs, recovers stale ones (spec 7, 4.4).

Run with `python -m lighthouse.worker`."""

import asyncio
import logging
import os
import signal
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Literal

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import func, select, text, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from lighthouse import clock
from lighthouse.config import Settings, get_settings
from lighthouse.db import make_engine, make_session_factory
from lighthouse.logging import configure_logging
from lighthouse.models import Run
from lighthouse.pipeline.llm import LLMClient, make_llm_client
from lighthouse.pipeline.run import execute_run
from lighthouse.scheduling import last_scheduled_start
from lighthouse.sources.arbeitnow import ArbeitnowSource
from lighthouse.sources.ashby import AshbySource
from lighthouse.sources.base import Source
from lighthouse.sources.greenhouse import GreenhouseSource
from lighthouse.sources.himalayas import HimalayasSource
from lighthouse.sources.hn import HNSource
from lighthouse.sources.lever import LeverSource
from lighthouse.sources.wwr import WWRSource

log = logging.getLogger(__name__)

STALE_AFTER = timedelta(minutes=5)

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


def decide(
    state: SchedulerState, now: datetime, interval: timedelta, stale_after: timedelta = STALE_AFTER
) -> Action:
    if state.running_run_id is not None:
        if state.running_heartbeat is None or now - state.running_heartbeat > stale_after:
            return ("recover", state.running_run_id)
        return ("wait",)
    if state.queued_run_id is not None:
        return ("start", state.queued_run_id, "manual")
    last = state.last_scheduled_start
    if last is None or now >= last + interval:
        return ("start", None, "scheduled")
    return ("wait",)


async def load_state(db: AsyncSession) -> SchedulerState:
    running = (
        await db.execute(select(Run).where(Run.status == "running").order_by(Run.id).limit(1))
    ).scalar_one_or_none()
    queued_id = (
        await db.execute(select(func.min(Run.id)).where(Run.status == "queued"))
    ).scalar_one()
    heartbeat = None
    if running is not None:
        heartbeat = running.heartbeat_at or running.started_at or running.queued_at
    return SchedulerState(
        queued_run_id=queued_id,
        running_run_id=running.id if running else None,
        running_heartbeat=heartbeat,
        last_scheduled_start=await last_scheduled_start(db),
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


async def _create_scheduled_run(session_factory: async_sessionmaker[AsyncSession]) -> int:
    async with session_factory() as db:
        run = Run(trigger="scheduled", status="queued", queued_at=clock.utcnow())
        db.add(run)
        await db.commit()
        return run.id


async def _fail_if_queued(session_factory: async_sessionmaker[AsyncSession], run_id: int, exc: Exception) -> None:
    """A run that failed before being marked running would otherwise be retried forever."""
    try:
        async with session_factory() as db:
            await db.execute(
                update(Run)
                .where(Run.id == run_id, Run.status == "queued")
                .values(status="failed", finished_at=clock.utcnow(), error_summary=f"{type(exc).__name__}: {exc}"[:1000])
            )
            await db.commit()
    except Exception:
        log.exception("could not mark run %d failed", run_id)


def _heartbeat_for(session_factory: async_sessionmaker[AsyncSession], run_id: int):
    async def beat() -> None:
        async with session_factory() as db:
            await db.execute(update(Run).where(Run.id == run_id).values(heartbeat_at=clock.utcnow()))
            await db.commit()

    return beat


async def tick(
    settings: Settings,
    session_factory: async_sessionmaker[AsyncSession],
    sources_factory: Callable[[], Sequence[Source]],
    llm_factory: Callable[[], LLMClient],
    *,
    check_migrations: bool = True,
    migration_head: str | None = None,
    stale_after: timedelta = STALE_AFTER,
) -> Action:
    """One scheduler iteration: load state, decide, act. Returns the action taken."""
    async with session_factory() as db:
        if check_migrations and await migration_pending(db, migration_head):
            log.error("Database migration pending; not starting runs")
            return ("wait",)
        state = await load_state(db)
    interval = timedelta(hours=settings.poll_interval_hours)
    action = decide(state, clock.utcnow(), interval, stale_after)
    if action[0] == "recover":
        await _recover(session_factory, action[1])
    elif action[0] == "start":
        run_id = action[1] if action[1] is not None else await _create_scheduled_run(session_factory)
        try:
            await execute_run(
                session_factory, run_id, sources_factory(), llm_factory(), settings,
                _heartbeat_for(session_factory, run_id),
            )
        except Exception as exc:
            log.exception("run %d raised; worker continues", run_id)
            await _fail_if_queued(session_factory, run_id, exc)
    return action


async def run_forever(
    settings: Settings,
    session_factory: async_sessionmaker[AsyncSession],
    poll_seconds: int = 30,
    *,
    sources_factory: Callable[[], Sequence[Source]],
    llm_factory: Callable[[], LLMClient],
    stop: asyncio.Event | None = None,
) -> None:
    stop = stop or asyncio.Event()
    head = alembic_head()
    while not stop.is_set():
        try:
            await tick(settings, session_factory, sources_factory, llm_factory, migration_head=head)
        except Exception:
            log.exception("scheduler tick failed")
        try:
            await asyncio.wait_for(stop.wait(), timeout=poll_seconds)
        except TimeoutError:
            pass


def default_sources() -> list[Source]:
    return [
        GreenhouseSource(), AshbySource(), LeverSource(),
        HimalayasSource(), ArbeitnowSource(), HNSource(), WWRSource(),
    ]


async def main() -> None:
    configure_logging()
    settings = get_settings()
    engine = make_engine(settings.database_url)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    http = make_llm_client()  # sources build their own client per run
    llm = LLMClient(
        settings.openrouter_api_key, settings.openrouter_model, http,
        reasoning=settings.openrouter_reasoning, provider_sort=settings.openrouter_provider_sort,
    )
    try:
        await run_forever(
            settings, make_session_factory(engine),
            sources_factory=default_sources, llm_factory=lambda: llm, stop=stop,
        )
    finally:
        await http.aclose()
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
