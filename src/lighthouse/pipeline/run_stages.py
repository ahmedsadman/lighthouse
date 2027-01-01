"""Stages of one run (spec 8). `run.py` calls them in order; each stage is a small function over `RunContext`."""

import asyncio
import dataclasses
import logging
import time
import zlib
from collections import Counter, deque
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import aclosing
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import Literal, TypeVar

from sqlalchemy import Row, case, delete, exists, func, insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from lighthouse.matching.index import TitleIndex, build_index, count_words, match_title
from lighthouse.matching.normalize import chip_key, chip_vocabulary
from lighthouse.models import (
    AtsBoard,
    Job,
    SearchLocation,
    SearchTitle,
    TitleChip,
    TitleWordCount,
    User,
    UserCitizenship,
    UserJob,
)
from lighthouse.pipeline.boards import add_discovered, discover, refresh_dataset
from lighthouse.pipeline.closure import close_missing, record_board_result
from lighthouse.pipeline.dedup import dedup_key
from lighthouse.pipeline.eligibility import ClassifiedJob, UserProfile, evaluate, location_facts, location_keep
from lighthouse.pipeline.gate import gate_prepped, join_prepped, prep, remote_match
from lighthouse.pipeline.llm import (
    Classification,
    JobForLLM,
    LLMClient,
    LLMJobError,
    LLMStopError,
    LLMTransientError,
    LLMUsage,
)
from lighthouse.pipeline.purge import purge_old
from lighthouse.pipeline.store import (
    CHUNK,
    CLS_FACTS,
    content_hash,
    listing_hashes,
    lookup_known,
    purged_keys,
    touch_seen,
    upsert_jobs,
)
from lighthouse.sources.ats_import import SUPPORTED_ATS
from lighthouse.sources.base import (
    ARBEITNOW_VISA_TAG,
    BoardRef,
    FetchBatch,
    FetchContext,
    RawJob,
    Source,
    describer,
    within_lookback,
)
from lighthouse.sources.http import make_client

log = logging.getLogger(__name__)

CLASSIFY_CONCURRENCY = 4
MAX_CLS_ATTEMPTS = 3
HEARTBEAT_SECONDS = 30
MAX_CONSECUTIVE_TRANSIENT = 5  # then stop calling OpenRouter for this run (like a key-limit stop)
GATE_COMMIT_EVERY = 500  # short write transactions while the gate's regex work runs
GATE_YIELD_EVERY = 200  # let heartbeats and the API run during long gate loops

# Source tags that change gate/eligibility outcomes; seeing one added to a known job re-evaluates it.
ELIGIBILITY_TAGS = frozenset({ARBEITNOW_VISA_TAG})

FUNNEL_KEYS = (
    "fetched",
    "unchanged",
    "new_or_changed",
    "title_match",
    "retried",
    "gate_passed",
    "classified",
    "dup_reused",
    "new_user_rows",
    "users_with_new",
)

T = TypeVar("T")

Key = tuple[str, str]
Describe = Callable[[RawJob], Awaitable[str | None]]  # a source's `describe` bound to the run's FetchContext


@dataclass(frozen=True)
class LLMOutcome:
    """How one LLM call ended: ok, stop (run-wide), transient (not the job's fault) or failed (counts)."""

    kind: Literal["ok", "stop", "transient", "failed"]
    error: str = ""


@dataclass
class RunContext:
    """Mutable state and totals of one run."""

    run_id: int
    now: datetime
    llm: LLMClient
    heartbeat: Callable[[], Awaitable[None]]
    funnel: Counter = field(default_factory=Counter)
    sources: dict[str, dict] = field(default_factory=dict)
    word_counts: Counter = field(default_factory=Counter)
    complete_boards: list[int] = field(default_factory=list)
    boards: dict = field(default_factory=dict)  # details.boards: dataset outcome and discovered count
    discovered: set[tuple[str, str, str]] = field(default_factory=set)  # (ats, slug, host) seen in other sources
    users_with_new: set[int] = field(default_factory=set)
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0
    llm_calls: int = 0  # billed responses (those that returned usage)
    tokens_reasoning: int = 0
    tokens_cached: int = 0
    providers: Counter = field(default_factory=Counter)  # provider name -> billed calls
    stop_reason: str | None = None
    transient_streak: int = 0
    _last_beat: float = field(default_factory=time.monotonic)

    def add_usage(self, usage: LLMUsage | None) -> None:
        if usage is None:
            return
        self.tokens_in += usage.tokens_in
        self.tokens_out += usage.tokens_out
        self.cost_usd += usage.cost_usd
        if usage.billed:  # details.llm.calls: responses that carried a usage object
            self.llm_calls += 1
        self.tokens_reasoning += usage.tokens_reasoning
        self.tokens_cached += usage.tokens_cached
        if usage.provider is not None:
            self.providers[usage.provider] += 1

    async def ask_llm(self, call: Awaitable[tuple[T, LLMUsage]]) -> tuple[T | None, LLMOutcome]:
        """Await one LLM call and keep the run's books: usage totals, the stop reason, and the transient streak
        (after MAX_CONSECUTIVE_TRANSIENT transient/config errors in a row the run stops calling the LLM).
        The result is None unless the outcome is "ok"."""
        try:
            result, usage = await call
        except LLMStopError as exc:
            self.stop_reason = self.stop_reason or str(exc)
            return None, LLMOutcome("stop", str(exc))
        except LLMTransientError as exc:
            self.transient_streak += 1
            if self.transient_streak >= MAX_CONSECUTIVE_TRANSIENT and self.stop_reason is None:
                self.stop_reason = f"{self.transient_streak} consecutive transient OpenRouter errors; last: {exc}"
            return None, LLMOutcome("transient", str(exc))
        except LLMJobError as exc:
            self.transient_streak = 0
            self.add_usage(exc.usage)
            return None, LLMOutcome("failed", str(exc))
        self.transient_streak = 0
        self.add_usage(usage)
        return result, LLMOutcome("ok")

    async def beat(self, force: bool = False) -> None:
        """Call the worker's heartbeat between stages (force) and at most every HEARTBEAT_SECONDS otherwise."""
        if force or time.monotonic() - self._last_beat >= HEARTBEAT_SECONDS:
            self._last_beat = time.monotonic()
            await self.heartbeat()


@dataclass
class Indexes:
    titles: TitleIndex
    profiles: dict[int, UserProfile]
    typed_titles: list[str]
    countries: frozenset[str]
    boards: list[BoardRef]
    residences: frozenset[str]


@dataclass
class Candidate:
    """A stored job that title-matched at least one approved user this run."""

    job_id: int
    source: str
    title: str
    company: str | None
    location: str | None
    remote_flag: bool | None
    tags: tuple[str, ...]
    content_hash: str
    dedup_key: str | None
    gate_status: str
    users: set[int]
    _description: str | None = None
    _description_z: bytes | None = None

    @classmethod
    def from_raw(
        cls,
        job_id: int,
        job: RawJob,
        users: set[int],
        chash: str,
        dkey: str | None,
        tags: tuple[str, ...] | None = None,
    ) -> "Candidate":
        """A candidate for a job fetched this run (gate pending, description already in memory)."""
        return cls(
            job_id,
            job.source,
            job.title,
            job.company,
            job.location,
            job.remote_flag,
            job.tags if tags is None else tags,
            chash,
            dkey,
            "pending",
            users,
            _description=job.description,
        )

    @property
    def description(self) -> str:
        if self._description is None:
            self._description = zlib.decompress(self._description_z).decode()
        return self._description

    def release_description(self) -> None:
        """Forget the decompressed description when it can be decompressed again (a stored job's blob is
        loaded); a fresh job's description exists only in memory and is kept."""
        if self._description_z is not None:
            self._description = None


def _owners(job: RawJob | Candidate, index: TitleIndex) -> set[int]:
    """Approved users whose titles match. HN comments are matched on their full text (several roles per post)."""
    text = job.description if job.source == "hn" and job.description is not None else job.title
    return {user_id for user_id, _ in match_title(text, index)}


def _is_http_url(url: str | None) -> bool:
    return bool(url) and url.strip().lower().startswith(("http://", "https://"))


def _chunks(items: list, size: int = CHUNK):
    for i in range(0, len(items), size):
        yield items[i : i + size]


# ─── 1. Purge ───────────────────────────────────────────────────────────


async def purge(db: AsyncSession, ctx: RunContext, retention: timedelta) -> None:
    await purge_old(db, ctx.now, retention)


# ─── 1b. Company boards ─────────────────────────────────────────────────


async def refresh_board_list(db: AsyncSession, ctx: RunContext, dataset_url: str, refresh_days: int) -> None:
    """Import the boards dataset when due, before the fetch inputs are built (new boards are fetched this run)."""
    ctx.boards = {**await refresh_dataset(db, dataset_url, refresh_days, ctx.now), "discovered": 0}


async def save_discovered(db: AsyncSession, ctx: RunContext) -> None:
    """Add the board links found in non-ATS jobs this run as `discovered` boards (fetched from the next run)."""
    ctx.boards["discovered"] = await add_discovered(db, ctx.discovered)


# ─── 2. Variants ────────────────────────────────────────────────────────


async def expand_variants(db: AsyncSession, ctx: RunContext) -> None:
    """LLM variants for approved users' titles that have no `origin='llm'` chips yet (CLASSIFY_CONCURRENCY calls
    at a time; each title's chips are committed as soon as they arrive)."""
    has_llm_chip = exists().where(TitleChip.title_id == SearchTitle.id, TitleChip.origin == "llm")
    rows = (
        await db.execute(
            select(SearchTitle.id, SearchTitle.title)
            .join(User, User.id == SearchTitle.user_id)
            .where(User.status == "approved", ~has_llm_chip)
            .order_by(SearchTitle.id)
        )
    ).all()
    known: dict[int, set[str]] = {title_id: set() for title_id, _ in rows}
    for chunk in _chunks(list(known)):
        for title_id, key in await db.execute(
            select(TitleChip.title_id, TitleChip.chip_normalized).where(TitleChip.title_id.in_(chunk))
        ):
            known[title_id].add(key)
    lock = asyncio.Lock()  # one AsyncSession: serialize writes

    async def expand_one(row: Row) -> None:
        title_id, title = row
        variants, outcome = await ctx.ask_llm(ctx.llm.expand_title(title))
        if outcome.kind in ("transient", "failed"):
            log.warning("variant generation failed for title %d: %s", title_id, outcome.error)
        if variants is None:
            return
        async with lock:
            for variant in variants:
                key = chip_key(variant)
                if key and key not in known[title_id]:
                    known[title_id].add(key)
                    db.add(TitleChip(title_id=title_id, chip=variant, chip_normalized=key, origin="llm"))
            await db.commit()

    await _bounded(ctx, rows, expand_one)


async def _bounded[U](ctx: RunContext, items: Sequence[U], handle: Callable[[U], Awaitable[None]]) -> None:
    """Run `handle` over `items` with CLASSIFY_CONCURRENCY workers.

    A stop (ctx.stop_reason), or an unexpected error in any worker, stops taking new work; in-flight items finish,
    then the unexpected error is re-raised.
    """
    queue = deque(items)
    failures: list[Exception] = []

    async def worker() -> None:
        while queue and ctx.stop_reason is None and not failures:
            try:
                await handle(queue.popleft())
            except Exception as exc:
                failures.append(exc)
                return
            await ctx.beat()

    await asyncio.gather(*(worker() for _ in range(min(CLASSIFY_CONCURRENCY, len(queue)))))
    if failures:
        raise failures[0]


# ─── 3. Indexes ─────────────────────────────────────────────────────────


async def build_indexes(db: AsyncSession) -> Indexes:
    """Title index, eligibility profiles and fetch inputs, from approved users only."""
    users = (await db.execute(select(User).where(User.status == "approved"))).scalars().all()
    ids = [u.id for u in users]
    citizenships: dict[int, set[str]] = {i: set() for i in ids}
    targets: dict[int, list[tuple[str, str | None]]] = {i: [] for i in ids}
    for user_id, country in await db.execute(
        select(UserCitizenship.user_id, UserCitizenship.country).where(UserCitizenship.user_id.in_(ids))
    ):
        citizenships[user_id].add(country)
    for user_id, country, city in await db.execute(
        select(SearchLocation.user_id, SearchLocation.country, SearchLocation.city)
        .where(SearchLocation.user_id.in_(ids))
        .order_by(SearchLocation.id)
    ):
        targets[user_id].append((country, city))
    titles = (
        await db.execute(
            select(SearchTitle.id, SearchTitle.user_id, SearchTitle.title).where(SearchTitle.user_id.in_(ids))
        )
    ).all()
    chips = [(user_id, title_id, title) for title_id, user_id, title in titles]  # the typed title is a variant
    chips += (
        await db.execute(
            select(SearchTitle.user_id, TitleChip.title_id, TitleChip.chip)
            .join(SearchTitle, SearchTitle.id == TitleChip.title_id)
            .where(SearchTitle.user_id.in_(ids))
        )
    ).all()
    word_freq = dict((await db.execute(select(TitleWordCount.word, TitleWordCount.count))).all())
    boards = await db.execute(
        select(AtsBoard.id, AtsBoard.ats, AtsBoard.slug, AtsBoard.host)
        .where(AtsBoard.active.is_(True))
        .order_by(AtsBoard.id)
    )
    return Indexes(
        titles=build_index(chips, word_freq),
        profiles={
            u.id: UserProfile(
                u.id, u.residence_country, u.timezone, frozenset(citizenships[u.id]), tuple(targets[u.id])
            )
            for u in users
        },
        typed_titles=sorted({title.casefold(): title for _, _, title in titles}.values()),
        countries=frozenset(c for ts in targets.values() for c, _ in ts),
        boards=[BoardRef(*b) for b in boards],
        residences=frozenset(u.residence_country for u in users if u.residence_country),
    )


# ─── 4–7. Fetch, identity dedup, title match, store ─────────────────────


async def fetch_and_store(
    db: AsyncSession,
    ctx: RunContext,
    idx: Indexes,
    sources: Sequence[Source],
    lookback: timedelta,
    himalayas_key: str,
    board_concurrency: int = 1,
) -> list[Candidate]:
    """Stream all sources; store title-matched new/changed jobs and touch known ones. Returns the candidates."""
    candidates: dict[int, Candidate] = {}
    seen: set[tuple[str, str]] = set()
    async with make_client() as http:
        fctx = FetchContext(
            http,
            idx.boards,
            idx.typed_titles,
            idx.countries,
            lookback,
            ctx.now,
            himalayas_key,
            residence_countries=idx.residences,
            board_concurrency=board_concurrency,
        )
        for source in sources:
            stats = ctx.sources.setdefault(
                source.name,
                {"fetched": 0, "new_or_changed": 0, "matched": 0, "errors": 0, "rate_limited": 0, "seconds": 0.0},
            )
            describe = describer(source)
            if describe is not None:
                stats.setdefault("described", 0)
                stats.setdefault("describe_errors", 0)
            bound = partial(describe, fctx) if describe is not None else None
            started = time.monotonic()
            async with aclosing(_safe_batches(source, fctx, stats)) as batches:
                async for batch in batches:
                    # outside the safety net: storage/pipeline errors fail the run
                    await _store_batch(db, ctx, idx, batch, stats, seen, candidates, lookback, bound)
                    await ctx.beat()
            stats["seconds"] = round(stats["seconds"] + time.monotonic() - started, 2)
            _log_source_summary(source.name, stats)
    return list(candidates.values())


def _log_source_summary(name: str, stats: dict) -> None:
    """One line per source; rate limits are reported here rather than per board (those are debug logs)."""
    level = logging.WARNING if stats["rate_limited"] else logging.INFO
    described = (
        f", {stats['described']} described, {stats['describe_errors']} describe errors" if "described" in stats else ""
    )
    log.log(
        level,
        "source %s: %d jobs fetched, %d errors, %d rate-limited (HTTP 429 after retries)%s, %.0fs",
        name,
        stats["fetched"],
        stats["errors"],
        stats["rate_limited"],
        described,
        stats["seconds"],
    )


async def _safe_batches(source: Source, fctx: FetchContext, stats: dict) -> AsyncIterator[FetchBatch]:
    """The source's batches. A source that raises ends its stream (counted as an error) instead of the run;
    errors raised by the caller while it handles a batch are not caught here."""
    batches = aiter(source.fetch(fctx))
    try:
        async for batch in batches:
            yield batch
    except Exception:  # sources should never raise; a broken one must not abort the run
        log.exception("source %s failed", source.name)
        stats["errors"] += 1
    finally:
        if hasattr(batches, "aclose"):
            await batches.aclose()


async def _store_batch(
    db: AsyncSession,
    ctx: RunContext,
    idx: Indexes,
    batch: FetchBatch,
    stats: dict,
    seen: set[tuple[str, str]],
    candidates: dict[int, Candidate],
    lookback: timedelta,
    describe: Describe | None = None,
) -> None:
    if batch.error:
        stats["errors"] += 1
    if batch.status == 429:
        stats["rate_limited"] += 1
    if batch.board_id is not None:
        await record_board_result(db, batch, ctx.now)
    stats["fetched"] += len(batch.jobs)
    ctx.funnel["fetched"] += len(batch.jobs)
    ctx.word_counts.update(count_words(j.title for j in batch.jobs))
    if batch.source not in SUPPORTED_ATS:
        for job in batch.jobs:
            ctx.discovered |= discover(f"{job.url}\n{job.description or ''}")

    keyed: dict[tuple[str, str], RawJob] = {}
    skipped_urls = 0
    for job in batch.jobs:
        if not _is_http_url(job.url):  # never store links users cannot safely open
            skipped_urls += 1
            continue
        key = (job.source, job.source_job_id)
        if key not in seen:  # the same posting twice in one run is processed once
            seen.add(key)
            keyed[key] = job
    known = await lookup_known(db, list(keyed))
    # Known keys were never purged, and unknown ones outside the lookback are dropped below anyway.
    purged = await purged_keys(
        db, [k for k, j in keyed.items() if k not in known and within_lookback(j, ctx.now, lookback)]
    )

    touch: list[int] = []
    unchanged_known: dict[int, RawJob] = {}
    listings: dict[int, str] = {}  # described known jobs found unchanged: fingerprint stored with the touch
    if any(j.description is None for j in keyed.values()):
        stored = await listing_hashes(
            db, [known[k][0] for k, j in keyed.items() if j.description is None and k in known]
        )
        keyed = await _resolve_deferred(
            ctx, idx, keyed, known, purged, lookback, stats, describe, stored, touch, unchanged_known
        )
    store: list[tuple[RawJob, set[int]]] = []
    hashes: dict[tuple[str, str], str] = {}  # each content hash is computed once
    for key, job in keyed.items():
        if key in purged:
            continue
        if key in known:
            job_id, old_hash = known[key]
            hashes[key] = content_hash(job)
            unchanged = old_hash == hashes[key]
            if unchanged or not within_lookback(job, ctx.now, lookback):
                touch.append(job_id)  # still listed: keep it open (closure)
                if unchanged:
                    ctx.funnel["unchanged"] += 1
                    unchanged_known[job_id] = job
                    if job.listing_hash is not None:
                        listings[job_id] = job.listing_hash
                continue
        elif not within_lookback(job, ctx.now, lookback):
            continue
        ctx.funnel["new_or_changed"] += 1
        stats["new_or_changed"] += 1
        users = _owners(job, idx.titles)
        if users:
            ctx.funnel["title_match"] += 1
            stats["matched"] += 1
            store.append((job, users))
        elif key in known:
            # Changed but no approved user wants it now: discard the change, keep the stored snapshot (and its
            # classification, shown in permanent logs) consistent, and keep it open.
            touch.append(known[key][0])

    if touch:
        await touch_seen(db, touch, ctx.now, listings)
    if unchanged_known:
        for c in await _refresh_known(db, ctx, idx, unchanged_known):
            candidates[c.job_id] = c
    for job, _ in store:
        key = (job.source, job.source_job_id)
        if key not in hashes:
            hashes[key] = content_hash(job)
    ids = await upsert_jobs(db, [job for job, _ in store], ctx.now, hashes) if store else {}
    for job, users in store:
        key = (job.source, job.source_job_id)
        candidates[ids[key]] = Candidate.from_raw(
            ids[key], job, users, hashes[key], dedup_key(job.company, job.title, job.location)
        )
    if batch.complete and batch.board_id is not None and not skipped_urls:
        ctx.complete_boards.append(batch.board_id)


async def _resolve_deferred(
    ctx: RunContext,
    idx: Indexes,
    keyed: dict[Key, RawJob],
    known: dict[Key, tuple[int, str]],
    purged: set[Key],
    lookback: timedelta,
    stats: dict,
    describe: Describe | None,
    stored_listings: dict[int, str | None],
    touch: list[int],
    unchanged_known: dict[int, RawJob],
) -> dict[Key, RawJob]:
    """Deferred jobs (listed without a description): title-match first and describe only what is needed.

    - nobody wants it: known → touched (kept open, stored snapshot kept; counted unchanged), new → not stored;
    - wanted, known, same stored listing fingerprint → unchanged (touch + `_refresh_known`), no request;
    - wanted, new (within the lookback) or listing changed / never fingerprinted → `describe` (sequentially,
      heartbeat kept alive); success → the job continues through the normal flow with its description, failure
      → known: touched, new: skipped this run (retried next run).

    Returns `keyed` with described jobs filled in and every other deferred job removed (handled here)."""
    resolved: dict[Key, RawJob] = {}
    for key, job in keyed.items():
        if job.description is not None or key in purged:  # purged keys are dropped by the caller
            resolved[key] = job
            continue
        job_id = known[key][0] if key in known else None
        if not _owners(job, idx.titles):
            if job_id is not None:
                touch.append(job_id)
                ctx.funnel["unchanged"] += 1
            elif within_lookback(job, ctx.now, lookback):
                ctx.funnel["new_or_changed"] += 1
                stats["new_or_changed"] += 1
            continue
        if job_id is not None and job.listing_hash is not None and stored_listings.get(job_id) == job.listing_hash:
            touch.append(job_id)
            unchanged_known[job_id] = job
            ctx.funnel["unchanged"] += 1
            continue
        if job_id is None and not within_lookback(job, ctx.now, lookback):
            continue
        text = None
        if describe is not None:
            text = await describe(job)
            await ctx.beat()
            stats["described" if text is not None else "describe_errors"] += 1
        else:
            log.warning("%s job %s has no description and its source cannot describe it", *key)
        if text is None:
            if job_id is not None:
                touch.append(job_id)  # still listed: keep it open; its listing is compared again next run
            continue
        resolved[key] = dataclasses.replace(job, description=text)
    return resolved


async def _refresh_known(db: AsyncSession, ctx: RunContext, idx: Indexes, seen: dict[int, RawJob]) -> list[Candidate]:
    """Known, unchanged jobs: merge newly observed source tags, deliver classified jobs to title-matched users
    who have no row yet (users approved or titles added since; no LLM), and return gate-failed jobs that gained
    an eligibility tag as candidates to re-gate. Pending jobs are retried by `load_pending`."""
    owners = {job_id: _owners(j, idx.titles) for job_id, j in seen.items()}
    wanted = [job_id for job_id, j in seen.items() if owners[job_id] or j.tags]
    regate: list[Candidate] = []
    deliver: dict[int, set[int]] = {}
    for chunk in _chunks(wanted):
        rows = await db.execute(
            select(Job.id, Job.cls_status, Job.gate_status, Job.source_tags, Job.dedup_key, Job.content_hash).where(
                Job.id.in_(chunk)
            )
        )
        for job_id, cls_status, gate_status, stored_tags, dkey, chash in rows:
            job, users = seen[job_id], owners[job_id]
            added = [t for t in job.tags if t not in (stored_tags or ())]
            if added:
                await db.execute(update(Job).where(Job.id == job_id).values(source_tags=[*(stored_tags or ()), *added]))
            if not users:
                continue
            if cls_status == "done":
                deliver[job_id] = users
            elif gate_status == "failed" and ELIGIBILITY_TAGS.intersection(added):
                await db.execute(
                    update(Job)
                    .where(Job.id == job_id)
                    .values(gate_status="pending", gate_paths=[], cls_status="pending")
                )
                c = Candidate.from_raw(job_id, job, users, chash, dkey, tags=(*(stored_tags or ()), *added))
                if job.description is None:  # deferred, same listing: the stored description is current
                    c._description_z = (await _descriptions_z(db, [job_id]))[job_id]
                regate.append(c)
    await _deliver_known(db, ctx, idx, deliver)
    await db.commit()
    return regate


async def load_pending(db: AsyncSession, ctx: RunContext, idx: Indexes, exclude: set[int]) -> list[Candidate]:
    """Pending jobs from earlier runs that still title-match an approved user (retried every run). Descriptions
    are loaded only where needed: HN posts (matched on their text) and the jobs that matched."""
    rows = [
        row
        for row in await db.execute(
            select(
                Job.id,
                Job.source,
                Job.title_raw,
                Job.company_raw,
                Job.location_raw,
                Job.source_remote_flag,
                Job.source_tags,
                Job.content_hash,
                Job.dedup_key,
                Job.gate_status,
            )
            .where(Job.cls_status == "pending", Job.gate_status != "failed", Job.closed_at.is_(None))
            .order_by(Job.id)
        )
        if row.id not in exclude
    ]
    blobs = await _descriptions_z(db, [row.id for row in rows if row.source == "hn"])
    found: list[Candidate] = []
    for job_id, source, title, company, location, flag, tags, chash, dkey, gate_status in rows:
        c = Candidate(
            job_id,
            source,
            title,
            company,
            location,
            flag,
            tuple(tags or ()),
            chash,
            dkey,
            gate_status,
            set(),
            _description_z=blobs.get(job_id),
        )
        c.users = _owners(c, idx.titles)
        if c.users:
            found.append(c)
    blobs |= await _descriptions_z(db, [c.job_id for c in found if c._description_z is None])
    for c in found:
        c._description_z = blobs[c.job_id]
    ctx.funnel["retried"] += len(found)
    return found


async def _descriptions_z(db: AsyncSession, job_ids: list[int]) -> dict[int, bytes]:
    found: dict[int, bytes] = {}
    for chunk in _chunks(job_ids):
        found.update((await db.execute(select(Job.id, Job.description_z).where(Job.id.in_(chunk)))).all())
    return found


# ─── 8–9. Location pre-filter and keyword gate ──────────────────────────


async def gate_candidates(
    db: AsyncSession, ctx: RunContext, idx: Indexes, candidates: list[Candidate]
) -> list[Candidate]:
    """Candidates passing the pre-filter for some title-matched user and the keyword gate (stored on the job)."""
    passed: list[Candidate] = []
    updates: list[dict] = []  # gate results, written in one executemany before each commit

    async def commit() -> None:
        if updates:
            await db.execute(update(Job), updates)
            updates.clear()
        await db.commit()

    for n, c in enumerate(candidates, 1):
        if n % GATE_COMMIT_EVERY == 0:
            await commit()
        if n % GATE_YIELD_EVERY == 0:
            await asyncio.sleep(0)
        title, description = prep(c.title), None  # each text is prepared once for both checks
        remote = bool(c.remote_flag)
        if not remote:
            description = prep(c.description)
            remote = remote_match(join_prepped(title, prep(c.location or ""), description))
        facts = location_facts(c.title, c.location, lambda c=c: c.description, remote)
        if not any(location_keep(facts, idx.profiles[u]) for u in c.users):
            c.release_description()
            continue  # stays pending: a later run may have a user it fits
        if c.gate_status == "pending":
            if description is None:
                description = prep(c.description)
            paths = gate_prepped(join_prepped(title, description), c.remote_flag, c.tags)
            c.gate_status = "passed" if paths else "failed"
            values = {"id": c.job_id, "gate_status": c.gate_status, "gate_paths": paths}
            if not paths:
                values["cls_status"] = "skipped"  # remembered by identity; re-gated only if content changes
            updates.append(values)
        if c.gate_status == "passed":
            passed.append(c)
        else:
            c.release_description()
    await commit()
    ctx.funnel["gate_passed"] += len(passed)
    return passed


# ─── 10. Cross-source dedup ─────────────────────────────────────────────


def _ambiguous(candidates: list[Candidate]) -> set[tuple[str, str]]:
    """(dedup key, source) pairs held by several candidates: distinct openings on one board, never merged."""
    counts = Counter((c.dedup_key, c.source) for c in candidates if c.dedup_key)
    return {pair for pair, n in counts.items() if n > 1}


async def reuse_duplicates(db: AsyncSession, ctx: RunContext, idx: Indexes, candidates: list[Candidate]) -> set[int]:
    """Copy an already classified original's facts onto candidates with the same dedup key from another source,
    delivering the original in the same commit. Returns the reused candidates' ids.

    Only cross-source pairs are duplicates (spec 10.2): two postings on the same board are distinct openings.
    """
    ambiguous = _ambiguous(candidates)
    keys = sorted({c.dedup_key for c in candidates if c.dedup_key})
    originals: dict[str, list[Row]] = {}
    for chunk in _chunks(keys):
        rows = await db.execute(
            select(Job.id, Job.dedup_key, Job.source, *_FACT_COLS)
            .where(Job.dedup_key.in_(chunk), Job.cls_status == "done", Job.duplicate_of.is_(None))
            .order_by(Job.id)
        )
        for row in rows:
            originals.setdefault(row.dedup_key, []).append(row)
    reused: set[int] = set()
    for c in candidates:
        if (c.dedup_key, c.source) in ambiguous:
            continue
        orig = next((o for o in originals.get(c.dedup_key, ()) if o.source != c.source and o.id != c.job_id), None)
        if orig is None:
            continue
        values = {name: getattr(orig, name) for name in CLS_FACTS} | {
            "duplicate_of": orig.id,
            "cls_status": "done",
            "cls_content_hash": c.content_hash,
            "classified_at": ctx.now,
            "cls_error": None,
        }
        await db.execute(update(Job).where(Job.id == c.job_id).values(**values))
        await deliver_job(db, ctx, idx, c)
        await db.commit()
        reused.add(c.job_id)
        ctx.funnel["dup_reused"] += 1
    return reused


def split_primaries(candidates: list[Candidate]) -> tuple[list[Candidate], list[Candidate]]:
    """Jobs to classify, and followers that copy a primary's result afterwards. A follower shares its dedup key
    with a lower-id primary from another source; same-source postings (distinct openings) are all primaries."""
    ambiguous = _ambiguous(candidates)
    groups: dict[str, list[Candidate]] = {}
    primaries: list[Candidate] = []
    followers: list[Candidate] = []
    for c in sorted(candidates, key=lambda c: c.job_id):
        group = groups.setdefault(c.dedup_key, []) if c.dedup_key else []
        if (c.dedup_key, c.source) not in ambiguous and any(p.source != c.source for p in group):
            followers.append(c)
        else:
            primaries.append(c)
            group.append(c)
    return primaries, followers


# ─── 11. Classify ───────────────────────────────────────────────────────


async def classify(db: AsyncSession, ctx: RunContext, idx: Indexes, candidates: list[Candidate]) -> None:
    """Classify with bounded concurrency; each result is saved and delivered in one commit.

    LLMStopError, or an unexpected error in any worker, stops taking new work; in-flight jobs finish and are
    saved, then the unexpected error is re-raised.
    """
    lock = asyncio.Lock()  # one AsyncSession: serialize writes

    async def classify_one(c: Candidate) -> None:
        job = JobForLLM(c.title, c.company, c.location, c.remote_flag, c.description)
        result, outcome = await ctx.ask_llm(ctx.llm.classify(job))
        if outcome.kind == "stop":
            return
        async with lock:
            if result is None:  # a transient error is not the job's fault: stays pending, attempts unchanged
                await _record_error(db, c, outcome.error, counts=outcome.kind == "failed")
                return
            await _save_classification(db, ctx, idx, c, result)
        ctx.funnel["classified"] += 1

    await _bounded(ctx, candidates, classify_one)


async def _record_error(db: AsyncSession, c: Candidate, error: str, counts: bool) -> None:
    """Store a classification error. One that `counts` uses up an attempt (the job fails after MAX_CLS_ATTEMPTS);
    a transient one leaves the attempts alone."""
    values: dict = {"cls_error": error[:500]}
    if counts:
        values |= {
            "cls_attempts": Job.cls_attempts + 1,
            "cls_status": case((Job.cls_attempts + 1 >= MAX_CLS_ATTEMPTS, "failed"), else_="pending"),
        }
    attempts = await db.scalar(update(Job).where(Job.id == c.job_id).values(**values).returning(Job.cls_attempts))
    await db.commit()
    if counts:
        log.warning("classification failed for job %d (attempt %d): %s", c.job_id, attempts, error)
    else:
        log.warning("classification of job %d hit a transient error: %s", c.job_id, error)


def _classification_values(cls: Classification) -> dict:
    scope = cls.remote_scope
    return {
        "relocation_support": cls.relocation_support,
        "visa_sponsorship": cls.visa_sponsorship,
        "work_auth_requirements": [r.model_dump() for r in cls.work_authorization_requirements],
        "work_mode": cls.work_mode,
        "employment_type": None,  # no longer asked of the model (spec 2026-12-29 section 3)
        "remote_scope_type": scope.type if scope else None,
        "remote_scope_values": list(scope.values) if scope else None,
        "locations": [loc.model_dump() for loc in cls.locations],
        "titles": list(cls.titles),
        "company": cls.company,
        "requirements": list(cls.requirements),
        "yoe_min": cls.yoe_min,
        "yoe_max": cls.yoe_max,
        "evidence": {"relocation": cls.relocation_evidence, "visa": cls.visa_evidence},
    }


async def _save_classification(
    db: AsyncSession, ctx: RunContext, idx: Indexes, c: Candidate, cls: Classification
) -> None:
    values = _classification_values(cls) | {
        "cls_status": "done",
        "cls_content_hash": c.content_hash,
        "classified_at": ctx.now,
        "cls_error": None,
        "duplicate_of": None,
    }
    if cls.posted_date is not None:  # only fills a date the source did not give
        stated = datetime(cls.posted_date.year, cls.posted_date.month, cls.posted_date.day, tzinfo=UTC)
        if stated <= ctx.now + timedelta(days=1):
            await db.execute(
                update(Job)
                .where(Job.id == c.job_id, Job.posted_at.is_(None))
                .values(posted_at=stated, posted_at_approx=False)
            )
    await db.execute(update(Job).where(Job.id == c.job_id).values(**values))
    await deliver_job(db, ctx, idx, c)
    await db.commit()


async def pending_count(db: AsyncSession, candidates: list[Candidate]) -> int:
    ids = [c.job_id for c in candidates]
    total = 0
    for chunk in _chunks(ids):
        total += await db.scalar(
            select(func.count()).select_from(Job).where(Job.id.in_(chunk), Job.cls_status == "pending")
        )
    return total


# ─── 12. Per-user eligibility → user_jobs ───────────────────────────────


def _classified(row: Row) -> ClassifiedJob:
    """`row` holds the `_DELIVERY_COLS` of one job."""
    return ClassifiedJob(
        relocation_support=row.relocation_support,
        visa_sponsorship=row.visa_sponsorship,
        work_auth_requirements=row.work_auth_requirements or [],
        work_mode=row.work_mode,
        remote_scope_type=row.remote_scope_type,
        remote_scope_values=row.remote_scope_values or [],
        locations=row.locations or [],
        source_tags=tuple(row.source_tags or ()),
    )


def _new_rows(ctx: RunContext, idx: Indexes, job: ClassifiedJob, target: int, users: set[int]) -> list[dict]:
    rows = []
    for user_id in sorted(users):
        result = evaluate(job, idx.profiles[user_id], ctx.now)
        if result is not None:
            rows.append(
                {
                    "user_id": user_id,
                    "job_id": target,
                    "match_kind": result.match_kind,
                    "remote_label": result.remote_label,
                    "run_id": ctx.run_id,
                    "first_shown_at": ctx.now,
                }
            )
    return rows


async def _insert_rows(db: AsyncSession, ctx: RunContext, new: list[dict]) -> None:
    if new:
        await db.execute(insert(UserJob), new)
        ctx.funnel["new_user_rows"] += len(new)
        ctx.users_with_new.update(r["user_id"] for r in new)


_FACT_COLS = tuple(getattr(Job, name) for name in CLS_FACTS)
_DELIVERY_COLS = (Job.id, Job.duplicate_of, Job.source_tags, *_FACT_COLS)


async def deliver_job(db: AsyncSession, ctx: RunContext, idx: Indexes, c: Candidate) -> None:
    """Add user_jobs rows for title-matched users the just-classified job is eligible for. Does not commit:
    callers commit together with the classification, so a crash can never leave a `done` job undelivered.

    Duplicates never get rows: their original is delivered instead. Existing rows are kept (permanent log).
    """
    await _deliver_known(db, ctx, idx, {c.job_id: c.users})


async def _deliver_known(db: AsyncSession, ctx: RunContext, idx: Indexes, owners: dict[int, set[int]]) -> None:
    """Batch form of `deliver_job` for classified jobs (job id -> title-matched users): one query for facts and
    one for existing rows per chunk. Does not commit."""
    for chunk in _chunks(sorted(owners)):
        rows = (await db.execute(select(*_DELIVERY_COLS).where(Job.id.in_(chunk)))).all()
        targets = {row.duplicate_of or row.id for row in rows}
        existing: dict[int, set[int]] = {}
        for user_id, job_id in await db.execute(
            select(UserJob.user_id, UserJob.job_id).where(UserJob.job_id.in_(targets))
        ):
            existing.setdefault(job_id, set()).add(user_id)
        new: list[dict] = []
        for row in rows:
            target = row.duplicate_of or row.id
            missing = owners[row.id] - existing.setdefault(target, set())
            if missing:
                added = _new_rows(ctx, idx, _classified(row), target, missing)
                existing[target].update(r["user_id"] for r in added)
                new += added
        await _insert_rows(db, ctx, new)


# ─── 13. Closure ────────────────────────────────────────────────────────


async def close_boards(db: AsyncSession, ctx: RunContext) -> None:
    """Close jobs missing from ATS boards fetched completely this run (their jobs were touched with ctx.now)."""
    for board_id in ctx.complete_boards:
        await close_missing(db, board_id, ctx.now)


# ─── 14. Word counts ────────────────────────────────────────────────────


async def save_word_counts(db: AsyncSession, ctx: RunContext) -> None:
    """Replace title_word_counts with this run's counts for words that appear in any variant.

    Skipped when nothing was fetched, so a run where every source failed keeps the previous rarity data.
    """
    if not ctx.funnel["fetched"]:
        return
    chips = list((await db.execute(select(TitleChip.chip))).scalars())
    chips += list((await db.execute(select(SearchTitle.title))).scalars())
    vocabulary = chip_vocabulary(chips)
    rows = [{"word": w, "count": n} for w, n in sorted(ctx.word_counts.items()) if w in vocabulary]
    await db.execute(delete(TitleWordCount))
    if rows:
        await db.execute(insert(TitleWordCount), rows)
    await db.commit()
