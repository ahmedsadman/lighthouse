"""One run of the pipeline (spec 8, steps 1-14). Stages live in `run_stages`; this module orders them and
owns the run row and the final report."""

import json
import logging
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import asdict, dataclass
from datetime import timedelta

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from lighthouse import clock
from lighthouse.config import Settings
from lighthouse.models import Run
from lighthouse.pipeline import run_stages as stages
from lighthouse.pipeline.llm import LLMClient
from lighthouse.sources.base import Source

log = logging.getLogger(__name__)
run_log = logging.getLogger("lighthouse.run")


@dataclass
class RunReport:
    run_id: int
    status: str
    jobs_fetched: int
    jobs_classified: int
    tokens_in: int
    tokens_out: int
    cost_usd: float
    details: dict
    error_summary: str | None


async def execute_run(
    session_factory: async_sessionmaker[AsyncSession],
    run_id: int,
    sources: Sequence[Source],
    llm: LLMClient,
    settings: Settings,
    heartbeat: Callable[[], Awaitable[None]],
    *,
    claim_token: str | None = None,
) -> RunReport | None:
    """Run the pipeline for an existing queued `runs` row, claiming it with `claim_token` (stored in `claimed_by`).

    Returns None, leaving the row untouched, when the run is no longer queued (another worker claimed it). Unexpected
    errors are re-raised; once this call has claimed the run they also mark it failed. An error before or while
    claiming leaves the row alone: it may be another worker's running run."""
    ctx = stages.RunContext(run_id=run_id, now=clock.utcnow(), llm=llm, heartbeat=heartbeat)
    claimed = False
    try:
        async with session_factory() as db:
            if not await _start(db, ctx, claim_token=claim_token):
                log.info("run %d already claimed", run_id)
                return None
            claimed = True
            report = await _pipeline(db, ctx, sources, settings)
    except Exception as exc:
        log.exception("run %d failed", run_id)
        if not claimed:
            raise
        report = _report(ctx, "failed", f"{type(exc).__name__}: {exc}"[:1000])
        try:
            async with session_factory() as db:
                await _write_run(db, report)
        except Exception:
            log.exception("could not mark run %d failed", run_id)
        _log_report(report)
        raise
    _log_report(report)
    return report


async def _pipeline(
    db: AsyncSession, ctx: stages.RunContext, sources: Sequence[Source], settings: Settings
) -> RunReport:
    await stages.purge(db, ctx, timedelta(days=settings.retention_days))
    await ctx.beat(force=True)
    await stages.refresh_board_list(db, ctx, settings.ats_dataset_url, settings.ats_dataset_refresh_days)
    await ctx.beat(force=True)
    await stages.expand_variants(db, ctx)
    await ctx.beat(force=True)
    idx = await stages.build_indexes(db)
    fresh = await stages.fetch_and_store(
        db,
        ctx,
        idx,
        sources,
        timedelta(days=settings.lookback_days),
        settings.himalayas_api_key,
        settings.fetch_concurrency,
    )
    await stages.save_discovered(db, ctx)
    await ctx.beat(force=True)
    retried = await stages.load_pending(db, ctx, idx, {c.job_id for c in fresh})
    passed = await stages.gate_candidates(db, ctx, idx, fresh + retried)
    await ctx.beat(force=True)

    # Steps 10-12: each classification or reuse is delivered (user_jobs) in the same commit.
    reused = await stages.reuse_duplicates(db, ctx, idx, passed)
    primaries, followers = stages.split_primaries([c for c in passed if c.job_id not in reused])
    await stages.classify(db, ctx, idx, primaries)
    await stages.reuse_duplicates(db, ctx, idx, followers)
    await ctx.beat(force=True)

    await stages.close_boards(db, ctx)
    await stages.save_word_counts(db, ctx)

    error_summary = None
    if ctx.stop_reason is not None:
        pending = await stages.pending_count(db, passed)
        error_summary = f"LLM stopped: {ctx.stop_reason}; {pending} jobs left pending"
    report = _report(ctx, "partial" if ctx.stop_reason else "ok", error_summary)
    await _write_run(db, report)
    return report


async def _start(db: AsyncSession, ctx: stages.RunContext, *, claim_token: str | None = None) -> bool:
    """Claim the run: queued -> running (owned by `claim_token`) in one atomic UPDATE. False when it is no longer
    queued."""
    result = await db.execute(
        update(Run)
        .where(Run.id == ctx.run_id, Run.status == "queued")
        .values(status="running", started_at=ctx.now, heartbeat_at=ctx.now, claimed_by=claim_token)
    )
    await db.commit()
    if result.rowcount:
        return True
    if await db.get(Run, ctx.run_id) is None:
        raise LookupError(f"run {ctx.run_id} does not exist")
    return False


def _report(ctx: stages.RunContext, status: str, error_summary: str | None) -> RunReport:
    funnel = {k: ctx.funnel[k] for k in stages.FUNNEL_KEYS} | {"users_with_new": len(ctx.users_with_new)}
    llm = {
        "calls": ctx.llm_calls,
        "tokens_reasoning": ctx.tokens_reasoning,
        "tokens_cached": ctx.tokens_cached,
        "providers": dict(ctx.providers.most_common()),
    }
    return RunReport(
        run_id=ctx.run_id,
        status=status,
        jobs_fetched=ctx.funnel["fetched"],
        jobs_classified=ctx.funnel["classified"],
        tokens_in=ctx.tokens_in,
        tokens_out=ctx.tokens_out,
        cost_usd=ctx.cost_usd,
        details={"funnel": funnel, "sources": ctx.sources, "boards": ctx.boards, "llm": llm},
        error_summary=error_summary,
    )


async def _write_run(db: AsyncSession, report: RunReport) -> None:
    run = await db.get(Run, report.run_id)
    if run is None:
        return
    run.status = report.status
    run.finished_at = clock.utcnow()
    run.jobs_fetched, run.jobs_classified = report.jobs_fetched, report.jobs_classified
    run.tokens_in, run.tokens_out, run.cost_usd = report.tokens_in, report.tokens_out, report.cost_usd
    run.details, run.error_summary = report.details, report.error_summary
    await db.commit()


def _log_report(report: RunReport) -> None:
    run_log.info(json.dumps({"event": "run_finished", **asdict(report)}))
