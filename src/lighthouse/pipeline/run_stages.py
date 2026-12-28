"""Stages of one run (spec 8). `run.py` calls them in order; each stage is a small function over `RunContext`."""

import asyncio
import logging
import time
import zlib
from collections import Counter, deque
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, exists, func, insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from lighthouse.matching.index import TitleIndex, build_index, count_words, match_title
from lighthouse.matching.normalize import chip_key, chip_vocabulary
from lighthouse.models import (AtsBoard, Job, SearchLocation, SearchTitle, TitleChip, TitleWordCount, User,
                               UserCitizenship, UserJob)
from lighthouse.pipeline.closure import close_missing, record_board_result
from lighthouse.pipeline.dedup import dedup_key
from lighthouse.pipeline.eligibility import ClassifiedJob, UserProfile, evaluate, location_prefilter
from lighthouse.pipeline.gate import gate, looks_remote
from lighthouse.pipeline.llm import (Classification, JobForLLM, LLMClient, LLMJobError, LLMStopError,
                                    LLMTransientError, LLMUsage)
from lighthouse.pipeline.purge import purge_old
from lighthouse.pipeline.store import CHUNK, content_hash, lookup_known, purged_keys, touch_seen, upsert_jobs
from lighthouse.sources.base import BoardRef, FetchBatch, FetchContext, RawJob, Source, within_lookback
from lighthouse.sources.http import make_client

log = logging.getLogger(__name__)

CLASSIFY_CONCURRENCY = 4
MAX_CLS_ATTEMPTS = 3
HEARTBEAT_SECONDS = 30
MAX_CONSECUTIVE_TRANSIENT = 5  # then stop calling OpenRouter for this run (like a key-limit stop)
GATE_COMMIT_EVERY = 500  # short write transactions while the gate's regex work runs

# Source tags that change gate/eligibility outcomes; seeing one added to a known job re-evaluates it.
ELIGIBILITY_TAGS = frozenset({"arbeitnow_visa"})

FUNNEL_KEYS = ("fetched", "unchanged", "new_or_changed", "title_match", "retried", "gate_passed", "classified",
               "dup_reused", "new_user_rows", "users_with_new")

# Classification facts copied from an original onto its cross-source duplicates.
CLS_FACTS = ("relocation_support", "visa_sponsorship", "work_auth_requirements", "work_mode", "employment_type",
             "remote_scope_type", "remote_scope_values", "locations", "titles", "company", "requirements",
             "yoe_min", "yoe_max", "evidence")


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
    users_with_new: set[int] = field(default_factory=set)
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0
    stop_reason: str | None = None
    transient_streak: int = 0
    _last_beat: float = field(default_factory=time.monotonic)

    def add_usage(self, usage: LLMUsage | None) -> None:
        if usage is None:
            return
        self.tokens_in += usage.tokens_in
        self.tokens_out += usage.tokens_out
        self.cost_usd += usage.cost_usd

    def llm_answered(self) -> None:
        self.transient_streak = 0

    def llm_transient(self, error: str) -> None:
        """Count a transient/config error; after MAX_CONSECUTIVE_TRANSIENT in a row, stop classifying."""
        self.transient_streak += 1
        if self.transient_streak >= MAX_CONSECUTIVE_TRANSIENT and self.stop_reason is None:
            self.stop_reason = f"{self.transient_streak} consecutive transient OpenRouter errors; last: {error}"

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
    residences: frozenset[str] = frozenset()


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

    @property
    def description(self) -> str:
        if self._description is None:
            self._description = zlib.decompress(self._description_z).decode()
        return self._description


def _owners(source: str, title: str, description: Callable[[], str], index: TitleIndex) -> set[int]:
    """Approved users whose titles match. HN comments are matched on their full text (several roles per post)."""
    text = description() if source == "hn" else title
    return {user_id for user_id, _ in match_title(text, index)}


def _is_http_url(url: str | None) -> bool:
    return bool(url) and url.strip().lower().startswith(("http://", "https://"))


def _chunks(items: list, size: int = CHUNK):
    for i in range(0, len(items), size):
        yield items[i : i + size]


# ─── 1. Purge ───────────────────────────────────────────────────────────


async def purge(db: AsyncSession, ctx: RunContext, retention: timedelta) -> None:
    await purge_old(db, ctx.now, retention)


# ─── 2. Variants ────────────────────────────────────────────────────────


async def expand_variants(db: AsyncSession, ctx: RunContext) -> None:
    """LLM variants for approved users' titles that have no `origin='llm'` chips yet."""
    has_llm_chip = exists().where(TitleChip.title_id == SearchTitle.id, TitleChip.origin == "llm")
    rows = (await db.execute(
        select(SearchTitle.id, SearchTitle.title).join(User, User.id == SearchTitle.user_id)
        .where(User.status == "approved", ~has_llm_chip).order_by(SearchTitle.id)
    )).all()
    for title_id, title in rows:
        try:
            variants, usage = await ctx.llm.expand_title(title)
        except LLMStopError as exc:
            ctx.stop_reason = str(exc)
            return
        except LLMTransientError as exc:
            log.warning("variant generation failed for title %d: %s", title_id, exc)
            ctx.llm_transient(str(exc))
            if ctx.stop_reason is not None:
                return
            continue
        except LLMJobError as exc:
            log.warning("variant generation failed for title %d: %s", title_id, exc)
            ctx.llm_answered()
            ctx.add_usage(exc.usage)
            continue
        ctx.llm_answered()
        ctx.add_usage(usage)
        known = set((await db.execute(
            select(TitleChip.chip_normalized).where(TitleChip.title_id == title_id))).scalars())
        for variant in variants:
            key = chip_key(variant)
            if key and key not in known:
                known.add(key)
                db.add(TitleChip(title_id=title_id, chip=variant, chip_normalized=key, origin="llm"))
        await db.commit()
        await ctx.beat()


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
        .where(SearchLocation.user_id.in_(ids)).order_by(SearchLocation.id)
    ):
        targets[user_id].append((country, city))
    titles = (await db.execute(
        select(SearchTitle.id, SearchTitle.user_id, SearchTitle.title).where(SearchTitle.user_id.in_(ids))
    )).all()
    chips = [(user_id, title_id, title) for title_id, user_id, title in titles]  # the typed title is a variant
    chips += (await db.execute(
        select(SearchTitle.user_id, TitleChip.title_id, TitleChip.chip)
        .join(SearchTitle, SearchTitle.id == TitleChip.title_id).where(SearchTitle.user_id.in_(ids))
    )).all()
    word_freq = dict((await db.execute(select(TitleWordCount.word, TitleWordCount.count))).all())
    boards = (await db.execute(select(AtsBoard).where(AtsBoard.active.is_(True)).order_by(AtsBoard.id))).scalars()
    return Indexes(
        titles=build_index(chips, word_freq),
        profiles={
            u.id: UserProfile(u.id, u.residence_country, u.timezone, frozenset(citizenships[u.id]),
                              tuple(targets[u.id]))
            for u in users
        },
        typed_titles=sorted({title.casefold(): title for _, _, title in titles}.values()),
        countries=frozenset(c for ts in targets.values() for c, _ in ts),
        boards=[BoardRef(b.id, b.ats, b.slug, b.host) for b in boards],
        residences=frozenset(u.residence_country for u in users if u.residence_country),
    )


# ─── 4–7. Fetch, identity dedup, title match, store ─────────────────────


async def fetch_and_store(db: AsyncSession, ctx: RunContext, idx: Indexes, sources: Sequence[Source],
                          lookback: timedelta, himalayas_key: str) -> list[Candidate]:
    """Stream all sources; store title-matched new/changed jobs and touch known ones. Returns the candidates."""
    candidates: dict[int, Candidate] = {}
    seen: set[tuple[str, str]] = set()
    async with make_client() as http:
        fctx = FetchContext(http, idx.boards, idx.typed_titles, idx.countries, lookback, ctx.now, himalayas_key,
                            residence_countries=idx.residences)
        for source in sources:
            stats = ctx.sources.setdefault(
                source.name, {"fetched": 0, "new_or_changed": 0, "matched": 0, "errors": 0, "seconds": 0.0})
            started = time.monotonic()
            batches = aiter(source.fetch(fctx))
            try:
                while True:
                    try:
                        batch = await anext(batches)
                    except StopAsyncIteration:
                        break
                    except Exception:  # sources should never raise; a broken one must not abort the run
                        log.exception("source %s failed", source.name)
                        stats["errors"] += 1
                        break
                    # outside the safety net: storage/pipeline errors fail the run
                    await _store_batch(db, ctx, idx, batch, stats, seen, candidates, lookback)
                    await ctx.beat()
            finally:
                if hasattr(batches, "aclose"):
                    await batches.aclose()
            stats["seconds"] = round(stats["seconds"] + time.monotonic() - started, 2)
    return list(candidates.values())


async def _store_batch(db: AsyncSession, ctx: RunContext, idx: Indexes, batch: FetchBatch, stats: dict,
                       seen: set[tuple[str, str]], candidates: dict[int, Candidate], lookback: timedelta) -> None:
    if batch.error:
        stats["errors"] += 1
    if batch.board_id is not None:
        await record_board_result(db, batch, ctx.now)
    stats["fetched"] += len(batch.jobs)
    ctx.funnel["fetched"] += len(batch.jobs)
    ctx.word_counts.update(count_words(j.title for j in batch.jobs))

    jobs: list[RawJob] = []
    skipped_urls = 0
    for job in batch.jobs:
        if not _is_http_url(job.url):  # never store links users cannot safely open
            skipped_urls += 1
            continue
        key = (job.source, job.source_job_id)
        if key not in seen:  # the same posting twice in one run is processed once
            seen.add(key)
            jobs.append(job)
    keys = [(j.source, j.source_job_id) for j in jobs]
    known = await lookup_known(db, keys)
    purged = await purged_keys(db, [k for k in keys if k not in known])

    touch: list[int] = []
    unchanged_known: dict[int, RawJob] = {}
    store: list[RawJob] = []
    matched: dict[tuple[str, str], set[int]] = {}
    for job, key in zip(jobs, keys, strict=True):
        if key in purged:
            continue
        if key in known:
            job_id, old_hash = known[key]
            unchanged = old_hash == content_hash(job)
            if unchanged or not within_lookback(job, ctx.now, lookback):
                touch.append(job_id)  # still listed: keep it open (closure)
                if unchanged:
                    ctx.funnel["unchanged"] += 1
                    unchanged_known[job_id] = job
                continue
        elif not within_lookback(job, ctx.now, lookback):
            continue
        ctx.funnel["new_or_changed"] += 1
        stats["new_or_changed"] += 1
        users = _owners(job.source, job.title, lambda j=job: j.description, idx.titles)
        if users:
            ctx.funnel["title_match"] += 1
            stats["matched"] += 1
            matched[key] = users
            store.append(job)
        elif key in known:
            # Changed but no approved user wants it now: discard the change, keep the stored snapshot (and its
            # classification, shown in permanent logs) consistent, and keep it open.
            touch.append(known[key][0])

    if touch:
        await touch_seen(db, touch, ctx.now)
    if unchanged_known:
        for c in await _refresh_known(db, ctx, idx, unchanged_known):
            candidates[c.job_id] = c
    ids = await upsert_jobs(db, store, ctx.now) if store else {}
    for job in store:
        key = (job.source, job.source_job_id)
        if key in matched:
            job_id = ids[key]
            candidates[job_id] = Candidate(
                job_id, job.source, job.title, job.company, job.location, job.remote_flag, job.tags,
                content_hash(job), dedup_key(job.company, job.title, job.location), "pending", matched[key],
                _description=job.description)
    if batch.complete and batch.board_id is not None and not skipped_urls:
        ctx.complete_boards.append(batch.board_id)


async def _refresh_known(db: AsyncSession, ctx: RunContext, idx: Indexes,
                         seen: dict[int, RawJob]) -> list[Candidate]:
    """Known, unchanged jobs: merge newly observed source tags, deliver classified jobs to title-matched users
    who have no row yet (users approved or titles added since; no LLM), and return gate-failed jobs that gained
    an eligibility tag as candidates to re-gate. Pending jobs are retried by `load_pending`."""
    owners = {job_id: _owners(j.source, j.title, lambda j=j: j.description, idx.titles) for job_id, j in seen.items()}
    wanted = [job_id for job_id, j in seen.items() if owners[job_id] or j.tags]
    regate: list[Candidate] = []
    deliver: dict[int, set[int]] = {}
    for chunk in _chunks(wanted):
        rows = await db.execute(
            select(Job.id, Job.cls_status, Job.gate_status, Job.duplicate_of, Job.source_tags, Job.dedup_key,
                   Job.content_hash).where(Job.id.in_(chunk)))
        for job_id, cls_status, gate_status, duplicate_of, stored_tags, dkey, chash in rows:
            job, users = seen[job_id], owners[job_id]
            added = [t for t in job.tags if t not in (stored_tags or ())]
            if added:
                await db.execute(update(Job).where(Job.id == job_id).values(source_tags=[*(stored_tags or ()), *added]))
            if not users:
                continue
            if cls_status == "done":
                deliver[job_id] = users
            elif gate_status == "failed" and ELIGIBILITY_TAGS.intersection(added):
                await db.execute(update(Job).where(Job.id == job_id).values(
                    gate_status="pending", gate_paths=[], cls_status="pending"))
                regate.append(Candidate(job_id, job.source, job.title, job.company, job.location, job.remote_flag,
                                        (*(stored_tags or ()), *added), chash, dkey, "pending", users,
                                        _description=job.description))
    await _deliver_known(db, ctx, idx, deliver)
    await db.commit()
    return regate


async def load_pending(db: AsyncSession, ctx: RunContext, idx: Indexes, exclude: set[int]) -> list[Candidate]:
    """Pending jobs from earlier runs that still title-match an approved user (retried every run)."""
    rows = await db.execute(
        select(Job.id, Job.source, Job.title_raw, Job.company_raw, Job.location_raw, Job.source_remote_flag,
               Job.source_tags, Job.content_hash, Job.dedup_key, Job.gate_status, Job.description_z)
        .where(Job.cls_status == "pending", Job.gate_status != "failed", Job.closed_at.is_(None))
        .order_by(Job.id)
    )
    found: list[Candidate] = []
    for job_id, source, title, company, location, flag, tags, chash, dkey, gate_status, desc_z in rows:
        if job_id in exclude:
            continue
        c = Candidate(job_id, source, title, company, location, flag, tuple(tags or ()), chash, dkey, gate_status,
                      set(), _description_z=desc_z)
        c.users = _owners(source, title, lambda c=c: c.description, idx.titles)
        if c.users:
            found.append(c)
    ctx.funnel["retried"] += len(found)
    return found


# ─── 8–9. Location pre-filter and keyword gate ──────────────────────────


async def gate_candidates(db: AsyncSession, ctx: RunContext, idx: Indexes,
                          candidates: list[Candidate]) -> list[Candidate]:
    """Candidates passing the pre-filter for some title-matched user and the keyword gate (stored on the job)."""
    passed: list[Candidate] = []
    for n, c in enumerate(candidates, 1):
        if n % GATE_COMMIT_EVERY == 0:
            await db.commit()
        remote = bool(c.remote_flag) or looks_remote(f"{c.title}\n{c.location or ''}\n{c.description}")
        if not any(location_prefilter(c.location, remote, idx.profiles[u]) for u in c.users):
            continue  # stays pending: a later run may have a user it fits
        if c.gate_status == "pending":
            paths = gate(c.title, c.description, c.remote_flag, c.tags)
            c.gate_status = "passed" if paths else "failed"
            values = {"gate_status": c.gate_status, "gate_paths": paths}
            if not paths:
                values["cls_status"] = "skipped"  # remembered by identity; re-gated only if content changes
            await db.execute(update(Job).where(Job.id == c.job_id).values(**values))
        if c.gate_status == "passed":
            passed.append(c)
    await db.commit()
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
    originals: dict[str, list[tuple]] = {}
    cols = [getattr(Job, name) for name in CLS_FACTS]
    for chunk in _chunks(keys):
        rows = await db.execute(
            select(Job.id, Job.dedup_key, Job.source, *cols)
            .where(Job.dedup_key.in_(chunk), Job.cls_status == "done", Job.duplicate_of.is_(None))
            .order_by(Job.id)
        )
        for row in rows:
            originals.setdefault(row[1], []).append(row)
    reused: set[int] = set()
    for c in candidates:
        if (c.dedup_key, c.source) in ambiguous:
            continue
        orig = next((o for o in originals.get(c.dedup_key, ()) if o[2] != c.source and o[0] != c.job_id), None)
        if orig is None:
            continue
        values = dict(zip(CLS_FACTS, orig[3:], strict=True)) | {
            "duplicate_of": orig[0], "cls_status": "done", "cls_content_hash": c.content_hash,
            "classified_at": ctx.now, "cls_error": None,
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
    queue = deque(candidates)
    lock = asyncio.Lock()  # one AsyncSession: serialize writes
    failures: list[Exception] = []

    async def classify_one(c: Candidate) -> None:
        job = JobForLLM(c.title, c.company, c.location, c.remote_flag, c.description)
        try:
            result, usage = await ctx.llm.classify(job)
        except LLMStopError as exc:
            ctx.stop_reason = ctx.stop_reason or str(exc)
            return
        except LLMTransientError as exc:  # not the job's fault: stays pending, attempts unchanged
            ctx.llm_transient(str(exc))
            async with lock:
                await _record_transient(db, c, str(exc))
            return
        except LLMJobError as exc:
            ctx.llm_answered()
            ctx.add_usage(exc.usage)
            async with lock:
                await _record_failure(db, c, str(exc))
            return
        ctx.llm_answered()
        ctx.add_usage(usage)
        async with lock:
            await _save_classification(db, ctx, idx, c, result)
        ctx.funnel["classified"] += 1

    async def worker() -> None:
        while queue and ctx.stop_reason is None and not failures:
            try:
                await classify_one(queue.popleft())
            except Exception as exc:
                failures.append(exc)
                return
            await ctx.beat()

    await asyncio.gather(*(worker() for _ in range(min(CLASSIFY_CONCURRENCY, len(queue)))))
    if failures:
        raise failures[0]


async def _record_failure(db: AsyncSession, c: Candidate, error: str) -> None:
    attempts = await db.scalar(select(Job.cls_attempts).where(Job.id == c.job_id)) + 1
    status = "failed" if attempts >= MAX_CLS_ATTEMPTS else "pending"
    await db.execute(update(Job).where(Job.id == c.job_id).values(
        cls_attempts=attempts, cls_status=status, cls_error=error[:500]))
    await db.commit()
    log.warning("classification failed for job %d (attempt %d): %s", c.job_id, attempts, error)


async def _record_transient(db: AsyncSession, c: Candidate, error: str) -> None:
    await db.execute(update(Job).where(Job.id == c.job_id).values(cls_error=error[:500]))
    await db.commit()
    log.warning("classification of job %d hit a transient error: %s", c.job_id, error)


def _classification_values(cls: Classification) -> dict:
    scope = cls.remote_scope
    return {
        "relocation_support": cls.relocation_support,
        "visa_sponsorship": cls.visa_sponsorship,
        "work_auth_requirements": [r.model_dump() for r in cls.work_authorization_requirements],
        "work_mode": cls.work_mode,
        "employment_type": cls.employment_type,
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


async def _save_classification(db: AsyncSession, ctx: RunContext, idx: Indexes, c: Candidate,
                               cls: Classification) -> None:
    values = _classification_values(cls) | {
        "cls_status": "done", "cls_content_hash": c.content_hash, "classified_at": ctx.now, "cls_error": None,
        "duplicate_of": None,
    }
    if cls.posted_date is not None:  # only fills a date the source did not give
        stated = datetime(cls.posted_date.year, cls.posted_date.month, cls.posted_date.day, tzinfo=UTC)
        if stated <= ctx.now + timedelta(days=1):
            await db.execute(update(Job).where(Job.id == c.job_id, Job.posted_at.is_(None))
                             .values(posted_at=stated, posted_at_approx=False))
    await db.execute(update(Job).where(Job.id == c.job_id).values(**values))
    await deliver_job(db, ctx, idx, c)
    await db.commit()


async def pending_count(db: AsyncSession, candidates: list[Candidate]) -> int:
    ids = [c.job_id for c in candidates]
    total = 0
    for chunk in _chunks(ids):
        total += await db.scalar(
            select(func.count()).select_from(Job).where(Job.id.in_(chunk), Job.cls_status == "pending"))
    return total


# ─── 12. Per-user eligibility → user_jobs ───────────────────────────────


def _classified(row: Sequence) -> ClassifiedJob:
    """`row` = (id, duplicate_of, source_tags, *CLS_FACTS)."""
    facts = dict(zip(CLS_FACTS, row[3:], strict=True))
    return ClassifiedJob(
        relocation_support=facts["relocation_support"],
        visa_sponsorship=facts["visa_sponsorship"],
        work_auth_requirements=facts["work_auth_requirements"] or [],
        work_mode=facts["work_mode"],
        remote_scope_type=facts["remote_scope_type"],
        remote_scope_values=facts["remote_scope_values"] or [],
        locations=facts["locations"] or [],
        source_tags=tuple(row[2] or ()),
    )


def _new_rows(ctx: RunContext, idx: Indexes, job: ClassifiedJob, target: int, users: set[int]) -> list[dict]:
    rows = []
    for user_id in sorted(users):
        result = evaluate(job, idx.profiles[user_id], ctx.now)
        if result is not None:
            rows.append({"user_id": user_id, "job_id": target, "match_kind": result.match_kind,
                         "remote_label": result.remote_label, "run_id": ctx.run_id, "first_shown_at": ctx.now})
    return rows


async def _insert_rows(db: AsyncSession, ctx: RunContext, new: list[dict]) -> None:
    if new:
        await db.execute(insert(UserJob), new)
        ctx.funnel["new_user_rows"] += len(new)
        ctx.users_with_new.update(r["user_id"] for r in new)
        ctx.funnel["users_with_new"] = len(ctx.users_with_new)


_DELIVERY_COLS = (Job.id, Job.duplicate_of, Job.source_tags, *(getattr(Job, name) for name in CLS_FACTS))


async def deliver_job(db: AsyncSession, ctx: RunContext, idx: Indexes, c: Candidate) -> None:
    """Add user_jobs rows for title-matched users the just-classified job is eligible for. Does not commit:
    callers commit together with the classification, so a crash can never leave a `done` job undelivered.

    Duplicates never get rows: their original is delivered instead. Existing rows are kept (permanent log).
    """
    row = (await db.execute(select(*_DELIVERY_COLS).where(Job.id == c.job_id))).one()
    target = row[1] or row[0]
    existing = set((await db.execute(select(UserJob.user_id).where(UserJob.job_id == target))).scalars())
    await _insert_rows(db, ctx, _new_rows(ctx, idx, _classified(row), target, c.users - existing))


async def _deliver_known(db: AsyncSession, ctx: RunContext, idx: Indexes, owners: dict[int, set[int]]) -> None:
    """Batch form of `deliver_job` for already classified jobs: one query for facts and one for existing rows
    per chunk. Does not commit."""
    for chunk in _chunks(sorted(owners)):
        rows = (await db.execute(select(*_DELIVERY_COLS).where(Job.id.in_(chunk)))).all()
        targets = {row[1] or row[0] for row in rows}
        existing: dict[int, set[int]] = {}
        for user_id, job_id in await db.execute(
            select(UserJob.user_id, UserJob.job_id).where(UserJob.job_id.in_(targets))
        ):
            existing.setdefault(job_id, set()).add(user_id)
        new: list[dict] = []
        for row in rows:
            target = row[1] or row[0]
            missing = owners[row[0]] - existing.setdefault(target, set())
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
