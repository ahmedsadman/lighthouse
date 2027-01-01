import dataclasses
import json
import logging
import sqlite3
import zlib
from datetime import timedelta

import pytest
import respx
from sqlalchemy import func, select
from sqlalchemy.exc import OperationalError

from lighthouse.config import Settings
from lighthouse.db import make_session_factory
from lighthouse.matching.normalize import builtin_chips, normalize
from lighthouse.models import (
    AtsBoard,
    Job,
    PurgedJob,
    Run,
    SearchLocation,
    SearchTitle,
    TitleChip,
    TitleWordCount,
    User,
    UserJob,
)
from lighthouse.pipeline import run as run_module
from lighthouse.pipeline import run_stages
from lighthouse.pipeline.llm import (
    Classification,
    LLMJobError,
    LLMStopError,
    LLMTransientError,
    LLMUsage,
    Loc,
    RemoteScope,
)
from lighthouse.pipeline.run import RunReport, execute_run
from lighthouse.pipeline.store import content_hash
from lighthouse.sources.base import FetchBatch, RawJob

ZERO = LLMUsage(0, 0, 0.0)


# ─── Fakes ──────────────────────────────────────────────────────────────


class FakeSource:
    def __init__(self, name: str, batches: list[FetchBatch]):
        self.name = name
        self.batches = batches
        self.contexts = []

    async def fetch(self, ctx):
        self.contexts.append(ctx)
        for b in self.batches:
            yield b


def relocation_cls(city="Berlin", country="DE") -> Classification:
    return Classification(
        relocation_support=True,
        visa_sponsorship="yes",
        titles=["Backend Engineer"],
        locations=[Loc(city=city, country=country)],
        work_mode="onsite",
    )


def remote_cls() -> Classification:
    return Classification(
        relocation_support=False,
        visa_sponsorship="not_mentioned",
        titles=["Registered Nurse"],
        work_mode="remote",
        remote_scope=RemoteScope(type="worldwide"),
    )


class FakeLLM:
    """`script` items are consumed per classify call (Classification or exception); then `by_title` is used."""

    def __init__(self, script=None, variants=None, cls_usage=ZERO, var_usage=ZERO):
        self.script = list(script or [])
        self.variants = variants or {}
        self.cls_usage = cls_usage
        self.var_usage = var_usage
        self.classified: list[str] = []
        self.expanded: list[str] = []

    @property
    def calls(self) -> int:
        return len(self.classified)

    @property
    def classified_titles(self) -> set[str]:
        return set(self.classified)

    async def classify(self, job):
        self.classified.append(job.title)
        if self.script:
            item = self.script.pop(0)
            if isinstance(item, Exception):
                raise item
            return item, self.cls_usage
        return (remote_cls() if "Nurse" in job.title else relocation_cls()), self.cls_usage

    async def expand_title(self, title):
        self.expanded.append(title)
        return list(self.variants.get(title, [])), self.var_usage


# ─── Helpers ────────────────────────────────────────────────────────────


def raw(
    sid,
    title,
    location,
    desc="",
    source="greenhouse",
    company="Kestrel Pay",
    remote=None,
    posted=None,
    board=None,
    tags=(),
):
    return RawJob(
        source, sid, f"https://jobs/{source}/{sid}", title, company, location, desc, posted, remote, tuple(tags), board
    )


BERLIN = raw("1", "Backend Engineer (Berlin)", "Berlin, Germany", "We offer visa sponsorship.")
PARIS = raw("2", "Backend Engineer (Paris)", "Paris, France", "We offer visa sponsorship.")
NURSE = raw("3", "Registered Nurse", "Remote", "Work from anywhere.", company="CarePlus", remote=True)
MARKETING = raw("4", "Marketing Manager", "Berlin, Germany", "Visa sponsorship.")
DATA = raw("5", "Data Engineer", "Remote", "Fully remote.", remote=True)
SCENARIO = [BERLIN, PARIS, NURSE, MARKETING, DATA]


def settings(**kw) -> Settings:
    kw.setdefault("ats_dataset_url", "")  # no dataset download unless a test asks for one
    return Settings(openrouter_api_key="k", secret_key="s", _env_file=None, **kw)


async def add_user(db, email, status, title, targets=(), residence=None, llm_chip=True) -> int:
    user = User(email=email, password_hash="x", status=status, residence_country=residence)
    db.add(user)
    await db.flush()
    for country, city in targets:
        db.add(SearchLocation(user_id=user.id, country=country, city=city))
    st = SearchTitle(user_id=user.id, title=title)
    db.add(st)
    await db.flush()
    for phrase in builtin_chips(title):
        db.add(
            TitleChip(
                title_id=st.id, chip=phrase, chip_normalized=" ".join(sorted(normalize(phrase))), origin="builtin"
            )
        )
    if llm_chip:  # pretend variants were generated earlier; this chip never matches the scenario jobs
        db.add(TitleChip(title_id=st.id, chip=f"{title} xyzzy", chip_normalized=f"{title} xyzzy", origin="llm"))
    await db.commit()
    return user.id


@pytest.fixture
async def users(session):
    a = await add_user(session, "a@x", "approved", "Backend Engineer", [("DE", "Berlin")], residence="EG")
    b = await add_user(session, "b@x", "approved", "Registered Nurse", [], residence="PT")
    c = await add_user(session, "c@x", "pending", "Data Engineer", [], residence="PT")
    return {"A": a, "B": b, "C": c}


async def new_run(db) -> int:
    run = Run(trigger="manual")
    db.add(run)
    await db.commit()
    return run.id


class Beat:
    def __init__(self):
        self.count = 0

    async def __call__(self):
        self.count += 1


async def run_once(engine, session, sources, llm, beat=None, cfg=None) -> RunReport | None:
    run_id = await new_run(session)
    return await execute_run(make_session_factory(engine), run_id, sources, llm, cfg or settings(), beat or Beat())


async def user_jobs(db, user_id) -> set[str]:
    rows = await db.execute(
        select(Job.title_raw).join(UserJob, UserJob.job_id == Job.id).where(UserJob.user_id == user_id)
    )
    return set(rows.scalars())


async def job_by_sid(db, sid, source="greenhouse") -> Job:
    stmt = select(Job).where(Job.source == source, Job.source_job_id == sid)
    return (await db.execute(stmt.execution_options(populate_existing=True))).scalar_one()


# ─── Tests ──────────────────────────────────────────────────────────────


async def test_only_needed_jobs_classified(engine, session, fixed_now, users):
    llm = FakeLLM()
    report = await run_once(engine, session, [FakeSource("greenhouse", [FetchBatch("greenhouse", SCENARIO)])], llm)
    assert llm.classified_titles == {"Backend Engineer (Berlin)", "Registered Nurse"}
    assert await user_jobs(session, users["A"]) == {"Backend Engineer (Berlin)"}
    assert await user_jobs(session, users["B"]) == {"Registered Nurse"}
    assert await user_jobs(session, users["C"]) == set()
    funnel = report.details["funnel"]
    assert funnel["title_match"] == 3
    assert funnel == {
        "fetched": 5,
        "unchanged": 0,
        "new_or_changed": 5,
        "title_match": 3,
        "retried": 0,
        "gate_passed": 2,
        "classified": 2,
        "dup_reused": 0,
        "new_user_rows": 2,
        "users_with_new": 2,
    }
    assert report.details["sources"]["greenhouse"] | {"seconds": 0} == {
        "fetched": 5,
        "new_or_changed": 5,
        "matched": 3,
        "errors": 0,
        "rate_limited": 0,
        "seconds": 0,
    }
    assert (report.status, report.jobs_fetched, report.jobs_classified, report.error_summary) == ("ok", 5, 2, None)
    stored = set((await session.execute(select(Job.title_raw))).scalars())
    assert stored == {"Backend Engineer (Berlin)", "Backend Engineer (Paris)", "Registered Nurse"}
    berlin = await job_by_sid(session, "1")
    assert (berlin.cls_status, berlin.gate_status, berlin.gate_paths) == ("done", "passed", ["relocation"])
    assert berlin.cls_content_hash == berlin.content_hash and berlin.classified_at == fixed_now.now
    assert berlin.locations == [{"city": "Berlin", "country": "DE"}] and berlin.visa_sponsorship == "yes"
    paris = await job_by_sid(session, "2")
    assert (paris.cls_status, paris.gate_status) == ("pending", "pending")
    row = (await session.execute(select(UserJob).where(UserJob.user_id == users["B"]))).scalar_one()
    assert (row.match_kind, row.remote_label, row.run_id) == ("remote", "worldwide", report.run_id)
    run = await session.get(Run, report.run_id)
    await session.refresh(run)
    assert (run.status, run.jobs_fetched, run.jobs_classified) == ("ok", 5, 2)
    assert run.started_at == fixed_now.now and run.finished_at is not None and run.details == report.details


async def test_himalayas_context_uses_approved_titles_and_countries(engine, session, fixed_now, users):
    session.add(AtsBoard(ats="greenhouse", slug="kestrel", origin="manual"))
    session.add(AtsBoard(ats="lever", slug="gone", origin="manual", active=False))
    await session.commit()
    await add_user(session, "jp@x", "pending", "Backend Engineer", [("JP", None)], residence="JP")
    src = FakeSource("himalayas", [])
    await run_once(engine, session, [src], FakeLLM())
    ctx = src.contexts[0]
    assert sorted(ctx.titles) == ["Backend Engineer", "Registered Nurse"]
    assert ctx.countries == frozenset({"DE"})
    assert ctx.residence_countries == frozenset({"EG", "PT"})  # approved users only
    assert [(b.ats, b.slug) for b in ctx.boards] == [("greenhouse", "kestrel")]
    assert ctx.lookback == timedelta(days=60) and ctx.now == fixed_now.now
    assert ctx.board_concurrency == 1  # FETCH_CONCURRENCY default: one board at a time


async def test_fetch_concurrency_setting_reaches_the_fetch_context(engine, session, fixed_now, users):
    src = FakeSource("greenhouse", [])
    await run_once(engine, session, [src], FakeLLM(), cfg=settings(fetch_concurrency=3))
    assert src.contexts[0].board_concurrency == 3


async def test_second_run_unchanged_jobs_not_reclassified(engine, session, fixed_now, users):
    src = FakeSource("greenhouse", [FetchBatch("greenhouse", SCENARIO)])
    await run_once(engine, session, [src], FakeLLM())
    fixed_now.advance(days=2)
    llm = FakeLLM()
    report = await run_once(engine, session, [src], llm)
    assert llm.calls == 0
    funnel = report.details["funnel"]
    assert (funnel["unchanged"], funnel["new_or_changed"], funnel["new_user_rows"]) == (3, 2, 0)
    assert (funnel["retried"], funnel["gate_passed"]) == (1, 0)  # Paris: re-checked, still fails the pre-filter
    assert (await job_by_sid(session, "1")).last_seen_at == fixed_now.now


async def test_changed_job_is_reclassified(engine, session, fixed_now, users):
    await run_once(engine, session, [FakeSource("greenhouse", [FetchBatch("greenhouse", [BERLIN])])], FakeLLM())
    changed = raw("1", BERLIN.title, BERLIN.location, "We offer visa sponsorship and relocation.")
    llm = FakeLLM()
    report = await run_once(engine, session, [FakeSource("greenhouse", [FetchBatch("greenhouse", [changed])])], llm)
    assert llm.calls == 1 and report.details["funnel"]["new_or_changed"] == 1
    assert report.details["funnel"]["new_user_rows"] == 0  # already in A's permanent log


async def test_hn_matches_on_description(engine, session, fixed_now, users):
    post = raw(
        "hn1",
        "Acme | Berlin | Onsite",
        None,
        "Hiring: Registered Nurse and Backend Engineer. Remote ok.",
        source="hn",
        company=None,
    )
    llm = FakeLLM(script=[remote_cls()])
    report = await run_once(engine, session, [FakeSource("hn", [FetchBatch("hn", [post])])], llm)
    assert report.details["funnel"]["title_match"] == 1 and llm.calls == 1
    assert await user_jobs(session, users["B"]) == {"Acme | Berlin | Onsite"}


async def test_duplicate_reuses_classification(engine, session, fixed_now, users):
    gh = raw("g1", "Backend Engineer", "Berlin, Germany", "Visa sponsorship offered.")
    hi = raw("h1", "Backend Engineer", "Berlin, Germany", "We sponsor visas.", source="himalayas")
    llm = FakeLLM()
    report = await run_once(
        engine,
        session,
        [
            FakeSource("greenhouse", [FetchBatch("greenhouse", [gh])]),
            FakeSource("himalayas", [FetchBatch("himalayas", [hi])]),
        ],
        llm,
    )
    assert llm.calls == 1
    assert report.details["funnel"]["dup_reused"] == 1
    original, dup = await job_by_sid(session, "g1"), await job_by_sid(session, "h1", "himalayas")
    assert dup.duplicate_of == original.id and dup.cls_status == "done"
    assert dup.locations == original.locations and dup.visa_sponsorship == original.visa_sponsorship
    assert dup.cls_content_hash == dup.content_hash
    rows = (await session.execute(select(UserJob.user_id, UserJob.job_id))).all()
    assert rows == [(users["A"], original.id)]


async def test_duplicate_in_later_run_reuses_existing_classification(engine, session, fixed_now, users):
    gh = raw("g1", "Backend Engineer", "Berlin, Germany", "Visa sponsorship offered.")
    await run_once(engine, session, [FakeSource("greenhouse", [FetchBatch("greenhouse", [gh])])], FakeLLM())
    hi = raw("h1", "Backend Engineer", "Berlin, Germany", "We sponsor visas.", source="himalayas")
    llm = FakeLLM()
    report = await run_once(engine, session, [FakeSource("himalayas", [FetchBatch("himalayas", [hi])])], llm)
    assert llm.calls == 0 and report.details["funnel"]["dup_reused"] == 1
    assert (await job_by_sid(session, "h1", "himalayas")).duplicate_of == (await job_by_sid(session, "g1")).id
    assert await session.scalar(select(func.count()).select_from(UserJob)) == 1


async def pending_count(db) -> int:
    return await db.scalar(
        select(func.count()).select_from(Job).where(Job.cls_status == "pending", Job.gate_status == "passed")
    )


async def test_key_limit_marks_partial_and_keeps_pending(engine, session, fixed_now, users):
    jobs = [
        raw(str(i), f"Backend Engineer {i}", "Berlin, Germany", "Visa sponsorship.", company=f"Co{i}") for i in range(3)
    ]
    llm = FakeLLM(script=[relocation_cls(), LLMStopError("key limit reached")])
    r = await run_once(engine, session, [FakeSource("greenhouse", [FetchBatch("greenhouse", jobs)])], llm)
    assert r.status == "partial" and await pending_count(session) >= 1
    assert llm.calls == 2 and r.jobs_classified == 1
    assert "key limit reached" in r.error_summary and "2 jobs left pending" in r.error_summary
    run = await session.get(Run, r.run_id)
    await session.refresh(run)
    assert (run.status, run.error_summary) == ("partial", r.error_summary)
    # next run picks the pending jobs up again
    llm2 = FakeLLM()
    r2 = await run_once(engine, session, [FakeSource("greenhouse", [FetchBatch("greenhouse", jobs)])], llm2)
    assert r2.status == "ok" and llm2.calls == 2 and await pending_count(session) == 0
    assert len(await user_jobs(session, users["A"])) == 3


async def test_job_error_retries_then_fails_after_3(engine, session, fixed_now, users):
    src = FakeSource("greenhouse", [FetchBatch("greenhouse", [BERLIN])])
    for attempt in (1, 2, 3):
        llm = FakeLLM(script=[LLMJobError("bad json")])
        report = await run_once(engine, session, [src], llm)
        job = await job_by_sid(session, "1")
        assert llm.calls == 1 and report.status == "ok"
        assert job.cls_attempts == attempt and job.cls_error == "bad json"
        assert job.cls_status == ("failed" if attempt == 3 else "pending")
    llm = FakeLLM()
    await run_once(engine, session, [src], llm)
    assert llm.calls == 0 and await user_jobs(session, users["A"]) == set()


async def test_pending_job_without_matching_user_not_retried(engine, session, fixed_now, users):
    src = FakeSource("greenhouse", [FetchBatch("greenhouse", [BERLIN])])
    await run_once(engine, session, [src], FakeLLM(script=[LLMJobError("boom")]))
    user = await session.get(User, users["A"])
    user.status = "suspended"
    await session.commit()
    llm = FakeLLM()
    await run_once(engine, session, [], llm)
    assert llm.calls == 0


async def test_variants_generated_for_titles_without_llm_chips(engine, session, fixed_now):
    a = await add_user(session, "a@x", "approved", "Backend Engineer", [("DE", None)], llm_chip=False)
    await add_user(session, "b@x", "approved", "Registered Nurse", llm_chip=True)
    await add_user(session, "c@x", "pending", "Data Engineer", llm_chip=False)
    llm = FakeLLM(variants={"Backend Engineer": ["api developer", "backend engineer"]})
    api = raw("9", "Senior API Developer", "Munich, Germany", "Visa sponsorship.")
    report = await run_once(engine, session, [FakeSource("greenhouse", [FetchBatch("greenhouse", [api])])], llm)
    assert llm.expanded == ["Backend Engineer"]
    chips = (
        await session.execute(
            select(TitleChip.chip, TitleChip.chip_normalized).where(
                TitleChip.origin == "llm", TitleChip.chip == "api developer"
            )
        )
    ).all()
    assert chips == [("api developer", "api developer")]
    assert report.details["funnel"]["title_match"] == 1
    assert await user_jobs(session, a) == {"Senior API Developer"}


async def test_report_totals_include_expansion_usage(engine, session, fixed_now):
    await add_user(session, "a@x", "approved", "Backend Engineer", [("DE", None)], llm_chip=False)
    llm = FakeLLM(
        variants={"Backend Engineer": ["server engineer"]},
        var_usage=LLMUsage(10, 5, 0.001),
        cls_usage=LLMUsage(100, 20, 0.01),
    )
    report = await run_once(engine, session, [FakeSource("greenhouse", [FetchBatch("greenhouse", [BERLIN])])], llm)
    assert (report.tokens_in, report.tokens_out) == (110, 25)
    assert report.cost_usd == pytest.approx(0.011)
    run = await session.get(Run, report.run_id)
    await session.refresh(run)
    assert (run.tokens_in, run.tokens_out, run.cost_usd) == (110, 25, pytest.approx(0.011))


async def test_report_details_llm_breakdown(engine, session, fixed_now):
    await add_user(session, "a@x", "approved", "Backend Engineer", [("DE", None)], llm_chip=False)
    llm = FakeLLM(
        variants={"Backend Engineer": ["server engineer"]},
        var_usage=LLMUsage(10, 5, 0.001, tokens_reasoning=3, tokens_cached=0, provider="PrimaLabs"),
        cls_usage=LLMUsage(100, 20, 0.01, tokens_reasoning=0, tokens_cached=64, provider="Baidu"),
    )
    jobs = [BERLIN, raw("2", BERLIN.title, BERLIN.location, BERLIN.description + " second")]
    report = await run_once(engine, session, [FakeSource("greenhouse", [FetchBatch("greenhouse", jobs)])], llm)
    assert report.details["llm"] == {
        "calls": 3,
        "tokens_reasoning": 3,
        "tokens_cached": 128,
        "providers": {"Baidu": 2, "PrimaLabs": 1},
    }
    run = await session.get(Run, report.run_id)
    await session.refresh(run)
    assert run.details["llm"] == report.details["llm"]


async def test_report_details_llm_is_zero_without_calls(engine, session, fixed_now):
    report = await run_once(engine, session, [], FakeLLM())
    assert report.details["llm"] == {"calls": 0, "tokens_reasoning": 0, "tokens_cached": 0, "providers": {}}


async def test_word_counts_saved_only_for_chip_words(engine, session, fixed_now, users):
    session.add(TitleWordCount(word="obsolete", count=7))
    await session.commit()
    jobs = [
        raw("1", "Backend Engineer", "Paris"),
        raw("2", "Marketing Manager", "Paris"),
        raw("3", "Backend Developer", "Paris"),
        raw("4", "Data Analyst", "Paris"),
    ]
    await run_once(engine, session, [FakeSource("greenhouse", [FetchBatch("greenhouse", jobs)])], FakeLLM())
    session.expire_all()
    counts = dict((await session.execute(select(TitleWordCount.word, TitleWordCount.count))).all())
    # vocabulary: chips of all users (incl. pending C's "data engineer" group)
    assert counts == {"backend": 2, "engineer": 1, "developer": 1, "data": 1}


async def test_word_counts_kept_when_nothing_fetched(engine, session, fixed_now, users):
    session.add(TitleWordCount(word="backend", count=7))
    await session.commit()
    await run_once(engine, session, [FakeSource("greenhouse", [FetchBatch("greenhouse", error="HTTP 500")])], FakeLLM())
    session.expire_all()
    assert (await session.execute(select(TitleWordCount.word, TitleWordCount.count))).all() == [("backend", 7)]


async def test_purge_runs_first(engine, session, fixed_now, users):
    old = fixed_now.now - timedelta(days=100)
    stale = raw("1", BERLIN.title, BERLIN.location, BERLIN.description, posted=old)
    from lighthouse.pipeline.store import upsert_jobs

    await upsert_jobs(session, [stale], old)
    # same posting listed again (unknown date this time): must not come back after the purge
    again = raw("1", BERLIN.title, BERLIN.location, BERLIN.description)
    llm = FakeLLM()
    report = await run_once(engine, session, [FakeSource("greenhouse", [FetchBatch("greenhouse", [again])])], llm)
    assert await session.scalar(select(func.count()).select_from(Job)) == 0
    assert await session.get(PurgedJob, ("greenhouse", "1")) is not None
    funnel = report.details["funnel"]
    assert (funnel["unchanged"], funnel["new_or_changed"], llm.calls) == (0, 0, 0)


async def test_lookback_skips_old_new_postings(engine, session, fixed_now, users):
    old = raw("1", BERLIN.title, BERLIN.location, BERLIN.description, posted=fixed_now.now - timedelta(days=61))
    report = await run_once(engine, session, [FakeSource("greenhouse", [FetchBatch("greenhouse", [old])])], FakeLLM())
    assert report.details["funnel"]["new_or_changed"] == 0
    assert await session.scalar(select(func.count()).select_from(Job)) == 0


async def test_closure_only_for_complete_batches(engine, session, fixed_now, users):
    ok_board = AtsBoard(ats="greenhouse", slug="ok", origin="manual")
    bad_board = AtsBoard(ats="greenhouse", slug="bad", origin="manual")
    session.add_all([ok_board, bad_board])
    await session.commit()
    kept = raw("k", "Backend Engineer A", "Paris", board=ok_board.id)
    gone = raw("g", "Backend Engineer B", "Paris", board=ok_board.id)
    other = raw("o", "Backend Engineer C", "Paris", board=bad_board.id)
    feed = raw("f", "Backend Engineer D", "Paris", source="wwr")
    first = [
        FakeSource(
            "greenhouse",
            [
                FetchBatch("greenhouse", [kept, gone], board_id=ok_board.id, complete=True),
                FetchBatch("greenhouse", [other], board_id=bad_board.id, complete=True),
            ],
        ),
        FakeSource("wwr", [FetchBatch("wwr", [feed])]),
    ]
    await run_once(engine, session, first, FakeLLM())
    now = fixed_now.advance(days=1)
    second = [
        FakeSource(
            "greenhouse",
            [
                FetchBatch("greenhouse", [kept], board_id=ok_board.id, complete=True),
                FetchBatch("greenhouse", board_id=bad_board.id, status=503, error="HTTP 503"),
            ],
        ),
        FakeSource("wwr", [FetchBatch("wwr", [])]),
    ]
    report = await run_once(engine, session, second, FakeLLM())
    assert (await job_by_sid(session, "g")).closed_at == now
    assert (await job_by_sid(session, "k")).closed_at is None
    assert (await job_by_sid(session, "o")).closed_at is None
    assert (await job_by_sid(session, "f", "wwr")).closed_at is None
    assert report.details["sources"]["greenhouse"]["errors"] == 1


async def test_rate_limited_boards_are_counted_and_logged_once_per_source(engine, session, fixed_now, users, caplog):
    caplog.set_level(logging.DEBUG)
    boards = [AtsBoard(ats="greenhouse", slug=f"b{i}", origin="manual") for i in range(4)]
    session.add_all(boards)
    await session.commit()
    limited = [FetchBatch("greenhouse", board_id=b.id, status=429, error="HTTP 429") for b in boards[:3]]
    src = FakeSource(
        "greenhouse", [*limited, FetchBatch("greenhouse", board_id=boards[3].id, status=503, error="HTTP 503")]
    )
    report = await run_once(engine, session, [src, FakeSource("wwr", [FetchBatch("wwr", [])])], FakeLLM())
    stats = report.details["sources"]
    assert (stats["greenhouse"]["errors"], stats["greenhouse"]["rate_limited"]) == (4, 3)
    assert stats["wwr"]["rate_limited"] == 0
    warnings = [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]
    assert not any("status=429" in m for m in warnings)  # no per-board warning for rate limits
    summary = [m for m in warnings if "rate-limited" in m]
    assert len(summary) == 1 and "greenhouse" in summary[0] and "3" in summary[0]
    per_board = [r for r in caplog.records if r.levelno == logging.DEBUG and "status=429" in r.getMessage()]
    assert len(per_board) == 3  # still visible at debug level


async def test_heartbeat_called_between_stages(engine, session, fixed_now, users):
    beat = Beat()
    await run_once(engine, session, [FakeSource("greenhouse", [FetchBatch("greenhouse", SCENARIO)])], FakeLLM(), beat)
    assert beat.count >= 5


async def test_unexpected_error_marks_run_failed(engine, session, fixed_now, users, caplog):
    caplog.set_level(logging.INFO, logger="lighthouse.run")

    class Boom:
        name = "greenhouse"

        async def classify(self, job):
            raise RuntimeError("kaput")

        async def expand_title(self, title):
            return [], ZERO

    run_id = await new_run(session)
    with pytest.raises(RuntimeError, match="kaput"):
        await execute_run(
            make_session_factory(engine),
            run_id,
            [FakeSource("greenhouse", [FetchBatch("greenhouse", [BERLIN])])],
            Boom(),
            settings(),
            Beat(),
        )
    run = await session.get(Run, run_id)
    await session.refresh(run)
    assert run.status == "failed" and "kaput" in run.error_summary and run.finished_at is not None
    lines = [json.loads(r.getMessage()) for r in caplog.records if r.name == "lighthouse.run"]
    assert [(x["event"], x["status"], x["run_id"]) for x in lines] == [("run_finished", "failed", run_id)]
    assert "kaput" in lines[0]["error_summary"]


@pytest.mark.parametrize("status", ["running", "ok"])
async def test_execute_run_leaves_a_run_claimed_elsewhere_untouched(engine, session, fixed_now, users, caplog, status):
    caplog.set_level(logging.INFO)
    t0 = fixed_now.now - timedelta(minutes=3)
    run = Run(trigger="scheduled", status=status, started_at=t0, heartbeat_at=t0)
    session.add(run)
    await session.commit()
    source, beat = FakeSource("greenhouse", [FetchBatch("greenhouse", [BERLIN])]), Beat()
    report = await execute_run(make_session_factory(engine), run.id, [source], FakeLLM(), settings(), beat)
    assert report is None
    await session.refresh(run)
    assert (run.status, run.started_at, run.heartbeat_at, run.finished_at) == (status, t0, t0, None)
    assert source.contexts == [] and beat.count == 0
    assert f"run {run.id} already claimed" in caplog.text
    assert not [r for r in caplog.records if r.name == "lighthouse.run"]  # no run_finished line


async def test_error_while_claiming_leaves_the_run_untouched(engine, session, fixed_now, users, caplog, monkeypatch):
    """The claim fails (e.g. the database stays locked by the worker that won it): the row is not this run's to fail."""
    caplog.set_level(logging.INFO)
    t0 = fixed_now.now - timedelta(minutes=3)
    run = Run(trigger="scheduled", status="running", started_at=t0, heartbeat_at=t0)
    session.add(run)
    await session.commit()

    async def locked(db, ctx, **kw):
        raise OperationalError("UPDATE runs", {}, sqlite3.OperationalError("database is locked"))

    monkeypatch.setattr(run_module, "_start", locked)
    source = FakeSource("greenhouse", [FetchBatch("greenhouse", [BERLIN])])
    with pytest.raises(OperationalError, match="database is locked"):
        await execute_run(make_session_factory(engine), run.id, [source], FakeLLM(), settings(), Beat())
    await session.refresh(run)
    assert (run.status, run.started_at, run.heartbeat_at, run.finished_at) == ("running", t0, t0, None)
    assert run.error_summary is None and source.contexts == []
    assert not [r for r in caplog.records if r.name == "lighthouse.run"]  # no run_finished line


async def test_execute_run_of_a_missing_run_raises(engine, fixed_now):
    with pytest.raises(LookupError, match="run 99 does not exist"):
        await execute_run(make_session_factory(engine), 99, [], FakeLLM(), settings(), Beat())


async def test_execute_run_claims_the_run_with_its_token(engine, session, fixed_now, users):
    run_id = await new_run(session)
    report = await execute_run(
        make_session_factory(engine), run_id, [], FakeLLM(), settings(), Beat(), claim_token="t1"
    )
    assert report is not None and report.status == "ok"
    run = await session.get(Run, run_id)
    await session.refresh(run)
    assert (run.status, run.claimed_by) == ("ok", "t1")


async def test_logs_one_run_finished_line(engine, session, fixed_now, users, caplog):
    caplog.set_level(logging.INFO, logger="lighthouse.run")
    report = await run_once(
        engine, session, [FakeSource("greenhouse", [FetchBatch("greenhouse", SCENARIO)])], FakeLLM()
    )
    lines = [json.loads(r.getMessage()) for r in caplog.records if r.name == "lighthouse.run"]
    assert len(lines) == 1
    assert lines[0]["event"] == "run_finished" and lines[0]["run_id"] == report.run_id
    assert lines[0]["status"] == "ok" and lines[0]["details"] == report.details


async def test_description_sent_to_llm_decompressed(engine, session, fixed_now, users):
    seen = []

    class Spy(FakeLLM):
        async def classify(self, job):
            seen.append(job.description)
            return await super().classify(job)

    src = FakeSource("greenhouse", [FetchBatch("greenhouse", [BERLIN])])
    await run_once(engine, session, [src], Spy(script=[LLMJobError("x")]))
    await run_once(engine, session, [src], Spy())  # retry reads the stored (compressed) description
    assert seen == [BERLIN.description, BERLIN.description]
    assert zlib.decompress((await job_by_sid(session, "1")).description_z).decode() == BERLIN.description


async def test_changed_job_nobody_wants_keeps_snapshot(engine, session, fixed_now, users):
    await run_once(engine, session, [FakeSource("greenhouse", [FetchBatch("greenhouse", [BERLIN])])], FakeLLM())
    user = await session.get(User, users["A"])
    user.status = "suspended"
    await session.commit()
    now = fixed_now.advance(days=1)
    changed = raw("1", BERLIN.title, BERLIN.location, "Totally new text.")
    report = await run_once(
        engine, session, [FakeSource("greenhouse", [FetchBatch("greenhouse", [changed])])], FakeLLM()
    )
    job = await job_by_sid(session, "1")
    assert report.details["funnel"]["title_match"] == 0
    assert job.cls_status == "done" and job.content_hash == job.cls_content_hash and job.last_seen_at == now


async def test_remote_stated_only_in_description_passes_prefilter(engine, session, fixed_now, users):
    job = raw("p1", "Backend Engineer", "Paris, France", "This role is fully remote across EMEA.")
    remote = Classification(
        relocation_support=False,
        visa_sponsorship="not_mentioned",
        titles=["Backend Engineer"],
        work_mode="remote",
        remote_scope=RemoteScope(type="worldwide"),
    )
    llm = FakeLLM(script=[remote])
    report = await run_once(engine, session, [FakeSource("greenhouse", [FetchBatch("greenhouse", [job])])], llm)
    assert llm.classified_titles == {"Backend Engineer"} and report.details["funnel"]["gate_passed"] == 1
    assert await user_jobs(session, users["A"]) == {"Backend Engineer"}


async def test_remote_job_in_a_foreign_country_is_not_classified(engine, session, fixed_now, users):
    job = raw("p2", "Backend Engineer", "San Francisco, CA", "This role is fully remote.")
    llm = FakeLLM()
    report = await run_once(engine, session, [FakeSource("greenhouse", [FetchBatch("greenhouse", [job])])], llm)
    assert llm.calls == 0 and report.details["funnel"]["gate_passed"] == 0
    stored = await job_by_sid(session, "p2")
    assert (stored.gate_status, stored.cls_status) == ("pending", "pending")  # a later user may fit it


async def test_crash_mid_classify_keeps_delivered_rows(engine, session, fixed_now, users):
    jobs = [
        raw(str(i), f"Backend Engineer {i}", "Berlin, Germany", "Visa sponsorship.", company=f"Co{i}") for i in range(2)
    ]
    src = FakeSource("greenhouse", [FetchBatch("greenhouse", jobs)])
    run_id = await new_run(session)
    with pytest.raises(RuntimeError, match="boom"):
        await execute_run(
            make_session_factory(engine),
            run_id,
            [src],
            FakeLLM(script=[relocation_cls(), RuntimeError("boom")]),
            settings(),
            Beat(),
        )
    assert await user_jobs(session, users["A"]) == {"Backend Engineer 0"}
    llm = FakeLLM()
    report = await run_once(engine, session, [src], llm)
    assert llm.classified == ["Backend Engineer 1"]
    assert await user_jobs(session, users["A"]) == {"Backend Engineer 0", "Backend Engineer 1"}
    assert report.details["funnel"]["new_user_rows"] == 1


async def test_storage_error_fails_run(engine, session, fixed_now, users, monkeypatch):
    from lighthouse.pipeline import run_stages

    async def broken(*args, **kwargs):
        raise RuntimeError("db down")

    monkeypatch.setattr(run_stages, "upsert_jobs", broken)
    run_id = await new_run(session)
    with pytest.raises(RuntimeError, match="db down"):
        await execute_run(
            make_session_factory(engine),
            run_id,
            [FakeSource("greenhouse", [FetchBatch("greenhouse", [BERLIN])])],
            FakeLLM(),
            settings(),
            Beat(),
        )
    run = await session.get(Run, run_id)
    await session.refresh(run)
    assert run.status == "failed" and "db down" in run.error_summary


async def test_source_raising_is_counted_not_fatal(engine, session, fixed_now, users):
    class Broken:
        name = "wwr"

        async def fetch(self, ctx):
            yield FetchBatch("wwr", [NURSE])
            raise ValueError("feed exploded")

    report = await run_once(engine, session, [Broken()], FakeLLM())
    assert report.status == "ok" and report.details["sources"]["wwr"]["errors"] == 1
    assert report.details["funnel"]["title_match"] == 1


async def test_gate_failed_job_skipped_and_not_regated(engine, session, fixed_now, users, monkeypatch):
    from lighthouse.pipeline import run_stages

    plain = raw("1", "Backend Engineer (Berlin)", "Berlin, Germany", "Great team, nice office.")
    src = FakeSource("greenhouse", [FetchBatch("greenhouse", [plain])])
    llm = FakeLLM()
    await run_once(engine, session, [src], llm)
    job = await job_by_sid(session, "1")
    assert (job.gate_status, job.gate_paths, job.cls_status, llm.calls) == ("failed", [], "skipped", 0)
    calls = []
    real_gate = run_stages.gate_prepped
    monkeypatch.setattr(run_stages, "gate_prepped", lambda *a: calls.append(a) or real_gate(*a))
    report = await run_once(engine, session, [src], llm)
    assert calls == [] and llm.calls == 0 and report.details["funnel"]["unchanged"] == 1
    assert (await job_by_sid(session, "1")).cls_status == "skipped"


# ─── Known unchanged jobs reach newly matching users (no LLM) ───────────


async def user_job_count(db) -> int:
    return await db.scalar(select(func.count()).select_from(UserJob))


async def test_user_approved_later_receives_existing_classified_job(engine, session, fixed_now, users):
    src = FakeSource("greenhouse", [FetchBatch("greenhouse", [BERLIN, NURSE])])
    await run_once(engine, session, [src], FakeLLM())
    late = await add_user(session, "d@x", "pending", "Backend Engineer", [("DE", "Berlin")], residence="BD")
    fixed_now.advance(days=1)
    await run_once(engine, session, [src], FakeLLM())
    assert await user_jobs(session, late) == set()  # still pending: runs ignore the user
    user = await session.get(User, late)
    user.status = "approved"
    await session.commit()
    fixed_now.advance(days=1)
    llm = FakeLLM()
    report = await run_once(engine, session, [src], llm)
    assert llm.calls == 0
    assert await user_jobs(session, late) == {"Backend Engineer (Berlin)"}
    assert await user_jobs(session, users["A"]) == {"Backend Engineer (Berlin)"}
    assert report.details["funnel"]["new_user_rows"] == 1 and report.details["funnel"]["unchanged"] == 2
    row = (await session.execute(select(UserJob).where(UserJob.user_id == late))).scalar_one()
    assert (row.match_kind, row.run_id) == ("relocation", report.run_id)
    # nothing new on the next run: no duplicate rows
    before = await user_job_count(session)
    again = await run_once(engine, session, [src], FakeLLM())
    assert await user_job_count(session) == before and again.details["funnel"]["new_user_rows"] == 0


async def test_existing_user_adding_title_receives_classified_jobs(engine, session, fixed_now, users):
    src = FakeSource("greenhouse", [FetchBatch("greenhouse", [BERLIN, NURSE])])
    await run_once(engine, session, [src], FakeLLM())
    st = SearchTitle(user_id=users["A"], title="Registered Nurse")
    session.add(st)
    await session.flush()
    session.add(TitleChip(title_id=st.id, chip="nurse xyzzy", chip_normalized="nurse xyzzy", origin="llm"))
    await session.commit()
    llm = FakeLLM()
    await run_once(engine, session, [src], llm)
    assert llm.calls == 0
    assert await user_jobs(session, users["A"]) == {"Backend Engineer (Berlin)", "Registered Nurse"}
    assert await user_jobs(session, users["B"]) == {"Registered Nurse"}
    assert await user_job_count(session) == 3


async def test_unchanged_duplicate_delivers_its_original(engine, session, fixed_now, users):
    gh = raw("g1", "Backend Engineer", "Berlin, Germany", "Visa sponsorship offered.")
    hi = raw("h1", "Backend Engineer", "Berlin, Germany", "We sponsor visas.", source="himalayas")
    await run_once(
        engine,
        session,
        [
            FakeSource("greenhouse", [FetchBatch("greenhouse", [gh])]),
            FakeSource("himalayas", [FetchBatch("himalayas", [hi])]),
        ],
        FakeLLM(),
    )
    late = await add_user(session, "d@x", "approved", "Backend Engineer", [("DE", None)], residence="BD")
    llm = FakeLLM()
    await run_once(engine, session, [FakeSource("himalayas", [FetchBatch("himalayas", [hi])])], llm)
    original = await job_by_sid(session, "g1")
    rows = (await session.execute(select(UserJob.job_id).where(UserJob.user_id == late))).scalars().all()
    assert llm.calls == 0 and rows == [original.id]


async def test_unchanged_skipped_job_stays_skipped_for_new_user(engine, session, fixed_now, users):
    plain = raw("1", "Backend Engineer (Berlin)", "Berlin, Germany", "Great team, nice office.")
    src = FakeSource("greenhouse", [FetchBatch("greenhouse", [plain])])
    await run_once(engine, session, [src], FakeLLM())
    await add_user(session, "d@x", "approved", "Backend Engineer", [("DE", None)], residence="BD")
    llm = FakeLLM()
    await run_once(engine, session, [src], llm)
    assert llm.calls == 0 and await user_job_count(session) == 0
    assert (await job_by_sid(session, "1")).cls_status == "skipped"


# ─── Arbeitnow visa tag observed later ──────────────────────────────────


def no_support_cls() -> Classification:
    return Classification(
        relocation_support=False,
        visa_sponsorship="not_mentioned",
        titles=["Backend Engineer"],
        locations=[Loc(city="Berlin", country="DE")],
        work_mode="onsite",
    )


async def test_visa_tag_added_later_is_merged_and_delivered(engine, session, fixed_now, users):
    untagged = raw("an1", "Backend Engineer", "Berlin", "Relocation package offered.", source="arbeitnow")
    await run_once(
        engine,
        session,
        [FakeSource("arbeitnow", [FetchBatch("arbeitnow", [untagged])])],
        FakeLLM(script=[no_support_cls()]),
    )
    assert await user_jobs(session, users["A"]) == set()
    tagged = raw(
        "an1", "Backend Engineer", "Berlin", "Relocation package offered.", source="arbeitnow", tags=("arbeitnow_visa",)
    )
    llm = FakeLLM()
    await run_once(engine, session, [FakeSource("arbeitnow", [FetchBatch("arbeitnow", [tagged])])], llm)
    job = await job_by_sid(session, "an1", "arbeitnow")
    assert llm.calls == 0 and job.source_tags == ["arbeitnow_visa"]
    assert await user_jobs(session, users["A"]) == {"Backend Engineer"}


async def test_visa_tag_added_later_regates_gate_failed_job(engine, session, fixed_now, users):
    untagged = raw("an2", "Backend Engineer", "Berlin", "Great team.", source="arbeitnow")
    src1 = FakeSource("arbeitnow", [FetchBatch("arbeitnow", [untagged])])
    await run_once(engine, session, [src1], FakeLLM())
    assert (await job_by_sid(session, "an2", "arbeitnow")).cls_status == "skipped"
    tagged = raw("an2", "Backend Engineer", "Berlin", "Great team.", source="arbeitnow", tags=("arbeitnow_visa",))
    llm = FakeLLM(script=[no_support_cls()])
    await run_once(engine, session, [FakeSource("arbeitnow", [FetchBatch("arbeitnow", [tagged])])], llm)
    job = await job_by_sid(session, "an2", "arbeitnow")
    assert llm.calls == 1 and (job.gate_status, job.cls_status) == ("passed", "done")
    assert job.gate_paths == ["relocation"]
    assert await user_jobs(session, users["A"]) == {"Backend Engineer"}


# ─── Same-board postings are distinct openings ──────────────────────────


async def test_same_source_identical_postings_both_classified(engine, session, fixed_now, users):
    one = raw("s1", "Backend Engineer", "Berlin, Germany", "Visa sponsorship.")
    two = raw("s2", "Backend Engineer", "Berlin, Germany", "Visa sponsorship, team two.")
    llm = FakeLLM()
    report = await run_once(engine, session, [FakeSource("greenhouse", [FetchBatch("greenhouse", [one, two])])], llm)
    assert llm.calls == 2 and report.details["funnel"]["dup_reused"] == 0
    a, b = await job_by_sid(session, "s1"), await job_by_sid(session, "s2")
    assert a.duplicate_of is None and b.duplicate_of is None
    rows = set((await session.execute(select(UserJob.job_id).where(UserJob.user_id == users["A"]))).scalars())
    assert rows == {a.id, b.id}


async def test_same_source_posting_in_later_run_not_merged(engine, session, fixed_now, users):
    one = raw("s1", "Backend Engineer", "Berlin, Germany", "Visa sponsorship.")
    await run_once(engine, session, [FakeSource("greenhouse", [FetchBatch("greenhouse", [one])])], FakeLLM())
    two = raw("s2", "Backend Engineer", "Berlin, Germany", "Visa sponsorship, team two.")
    llm = FakeLLM()
    await run_once(engine, session, [FakeSource("greenhouse", [FetchBatch("greenhouse", [one, two])])], llm)
    assert llm.calls == 1 and (await job_by_sid(session, "s2")).duplicate_of is None
    assert await user_job_count(session) == 2


async def test_two_same_source_postings_not_merged_into_other_source(engine, session, fixed_now, users):
    hi = raw("h1", "Backend Engineer", "Berlin, Germany", "We sponsor visas.", source="himalayas")
    await run_once(engine, session, [FakeSource("himalayas", [FetchBatch("himalayas", [hi])])], FakeLLM())
    one = raw("s1", "Backend Engineer", "Berlin, Germany", "Visa sponsorship.")
    two = raw("s2", "Backend Engineer", "Berlin, Germany", "Visa sponsorship, team two.")
    llm = FakeLLM()
    await run_once(engine, session, [FakeSource("greenhouse", [FetchBatch("greenhouse", [one, two])])], llm)
    assert llm.calls == 2  # ambiguous: which one is the repost? classify both (duplicates over misses)
    assert (await job_by_sid(session, "s1")).duplicate_of is None
    assert (await job_by_sid(session, "s2")).duplicate_of is None


# ─── Ingestion hygiene ──────────────────────────────────────────────────


async def test_non_http_urls_skipped_and_board_not_closed(engine, session, fixed_now, users):
    board = AtsBoard(ats="greenhouse", slug="kestrel", origin="manual")
    session.add(board)
    await session.commit()
    good = raw("k1", "Backend Engineer A", "Berlin, Germany", "Visa sponsorship.", board=board.id)
    other = raw("k2", "Backend Engineer B", "Berlin, Germany", "Visa sponsorship.", board=board.id)
    await run_once(
        engine,
        session,
        [FakeSource("greenhouse", [FetchBatch("greenhouse", [good, other], board_id=board.id, complete=True)])],
        FakeLLM(),
    )
    bad = RawJob(
        "greenhouse",
        "k3",
        "javascript:alert(1)",
        "Backend Engineer C",
        "Kestrel Pay",
        "Berlin, Germany",
        "Visa sponsorship.",
        None,
        None,
        (),
        board.id,
    )
    mail = RawJob(
        "greenhouse",
        "k4",
        "mailto:jobs@kestrel.example",
        "Backend Engineer D",
        "Kestrel Pay",
        "Berlin, Germany",
        "Visa sponsorship.",
        None,
        None,
        (),
        board.id,
    )
    fixed_now.advance(days=1)
    await run_once(
        engine,
        session,
        [FakeSource("greenhouse", [FetchBatch("greenhouse", [good, bad, mail], board_id=board.id, complete=True)])],
        FakeLLM(),
    )
    stored = set((await session.execute(select(Job.source_job_id))).scalars())
    assert stored == {"k1", "k2"}
    assert (await job_by_sid(session, "k2")).closed_at is None  # batch had skipped items: no closure


async def test_gate_commits_in_chunks(monkeypatch):
    from lighthouse.matching.index import build_index
    from lighthouse.pipeline import run_stages
    from lighthouse.pipeline.eligibility import UserProfile

    class CountingDB:
        def __init__(self):
            self.commits = 0
            self.executes = 0
            self.rows = 0

        async def execute(self, stmt, params=None):
            self.executes += 1
            self.rows += len(params or ())

        async def commit(self):
            self.commits += 1

    monkeypatch.setattr(run_stages, "GATE_COMMIT_EVERY", 2)
    idx = run_stages.Indexes(
        build_index([], {}), {1: UserProfile(1, None, None, frozenset(), ())}, [], frozenset(), [], frozenset()
    )
    cands = [
        run_stages.Candidate(
            i,
            "greenhouse",
            "Backend Engineer",
            None,
            "Remote",
            True,
            (),
            "h",
            None,
            "pending",
            {1},
            _description="Remote",
        )
        for i in range(5)
    ]
    db = CountingDB()
    ctx = run_stages.RunContext(run_id=1, now=None, llm=None, heartbeat=Beat())
    passed = await run_stages.gate_candidates(db, ctx, idx, cands)
    assert len(passed) == 5 and db.commits == 3
    assert db.executes == 3 and db.rows == 5  # one batched UPDATE per transaction


# ─── LLM resilience ─────────────────────────────────────────────────────


def backend_jobs(n):
    return [
        raw(str(i), f"Backend Engineer {i}", "Berlin, Germany", "Visa sponsorship.", company=f"Co{i}") for i in range(n)
    ]


async def test_transient_errors_do_not_count_attempts(engine, session, fixed_now, users):
    src = FakeSource("greenhouse", [FetchBatch("greenhouse", [BERLIN])])
    for _ in range(4):
        await run_once(engine, session, [src], FakeLLM(script=[LLMTransientError("OpenRouter returned 429")]))
    job = await job_by_sid(session, "1")
    assert (job.cls_attempts, job.cls_status) == (0, "pending") and "429" in job.cls_error
    llm = FakeLLM()
    await run_once(engine, session, [src], llm)
    assert llm.calls == 1 and await user_jobs(session, users["A"]) == {"Backend Engineer (Berlin)"}


async def test_five_consecutive_transient_errors_stop_the_run(engine, session, fixed_now, users, monkeypatch):
    from lighthouse.pipeline import run_stages

    monkeypatch.setattr(run_stages, "CLASSIFY_CONCURRENCY", 1)
    errors = [LLMTransientError(f"OpenRouter returned 503: down {i}") for i in range(5)]
    llm = FakeLLM(script=errors)
    report = await run_once(
        engine, session, [FakeSource("greenhouse", [FetchBatch("greenhouse", backend_jobs(8))])], llm
    )
    assert llm.calls == 5 and report.status == "partial"
    assert "5 consecutive transient OpenRouter errors" in report.error_summary
    assert "503: down 4" in report.error_summary and "8 jobs left pending" in report.error_summary
    attempts = set((await session.execute(select(Job.cls_attempts))).scalars())
    assert attempts == {0}


async def test_success_resets_transient_streak(engine, session, fixed_now, users, monkeypatch):
    from lighthouse.pipeline import run_stages

    monkeypatch.setattr(run_stages, "CLASSIFY_CONCURRENCY", 1)
    t = lambda: LLMTransientError("OpenRouter returned 429")  # noqa: E731
    llm = FakeLLM(script=[t(), t(), t(), t(), relocation_cls(), t(), t(), t(), t()])
    report = await run_once(
        engine, session, [FakeSource("greenhouse", [FetchBatch("greenhouse", backend_jobs(10))])], llm
    )
    assert report.status == "ok" and llm.calls == 10 and report.jobs_classified == 2


async def test_schema_failure_usage_counted_in_totals(engine, session, fixed_now, users):
    usage = LLMUsage(300, 40, 0.002)
    llm = FakeLLM(script=[LLMJobError("schema mismatch", usage=usage)])
    report = await run_once(engine, session, [FakeSource("greenhouse", [FetchBatch("greenhouse", [BERLIN])])], llm)
    assert (report.tokens_in, report.tokens_out, report.cost_usd) == (300, 40, pytest.approx(0.002))
    assert report.details["llm"]["calls"] == 1 and report.details["llm"]["providers"] == {}
    assert (await job_by_sid(session, "1")).cls_attempts == 1


async def test_transient_errors_in_variant_generation_stop_after_five(engine, session, fixed_now):
    for i in range(6):
        await add_user(session, f"u{i}@x", "approved", f"Title{i} Engineer", [("DE", None)], llm_chip=False)

    class Flaky(FakeLLM):
        async def expand_title(self, title):
            self.expanded.append(title)
            raise LLMTransientError("OpenRouter returned 500")

    llm = Flaky()
    report = await run_once(engine, session, [], llm)
    assert len(llm.expanded) == 5 and report.status == "partial"
    assert "5 consecutive transient OpenRouter errors" in report.error_summary


# ─── Company boards: dataset import and discovery ───────────────────────

DATASET_URL = "https://example.com/boards.csv"


async def _all_boards(session) -> dict[tuple[str, str], AtsBoard]:
    session.expire_all()
    return {(b.ats, b.slug): b for b in (await session.execute(select(AtsBoard))).scalars()}


async def test_run_imports_dataset_before_fetching(engine, session, fixed_now, users):
    src = FakeSource("greenhouse", [])
    with respx.mock() as mock:
        mock.get(DATASET_URL).respond(200, content=b"ats,slug\ngreenhouse,kestrel\n")
        report = await run_once(engine, session, [src], FakeLLM(), cfg=settings(ats_dataset_url=DATASET_URL))
    assert report.status == "ok"
    assert report.details["boards"] == {"dataset": "imported 1 new", "discovered": 0}
    assert [(b.ats, b.slug) for b in src.contexts[0].boards] == [("greenhouse", "kestrel")]  # fetched this run
    with respx.mock():  # fresh now: no request
        again = await run_once(engine, session, [src], FakeLLM(), cfg=settings(ats_dataset_url=DATASET_URL))
    assert again.details["boards"]["dataset"] == "skipped (fresh)"


async def test_dataset_download_failure_does_not_fail_the_run(engine, session, fixed_now, users):
    session.add(AtsBoard(ats="greenhouse", slug="kept", origin="dataset"))
    await session.commit()
    with respx.mock() as mock:
        mock.get(DATASET_URL).respond(503)
        report = await run_once(
            engine,
            session,
            [FakeSource("greenhouse", [FetchBatch("greenhouse", [BERLIN])])],
            FakeLLM(),
            cfg=settings(ats_dataset_url=DATASET_URL, ats_dataset_refresh_days=0),
        )
    assert report.status == "ok" and report.error_summary is None
    assert report.details["boards"] == {"dataset": "error", "dataset_error": "HTTP 503", "discovered": 0}
    assert report.details["funnel"]["classified"] == 1
    assert set(await _all_boards(session)) == {("greenhouse", "kept")}
    run = await session.get(Run, report.run_id)
    await session.refresh(run)
    assert run.details["boards"]["dataset"] == "error"


async def test_disabled_dataset_is_reported(engine, session, fixed_now, users):
    report = await run_once(engine, session, [], FakeLLM())
    assert report.details["boards"] == {"dataset": "disabled", "discovered": 0}


async def test_board_links_in_other_sources_become_discovered_boards(engine, session, fixed_now, users):
    session.add(AtsBoard(ats="lever", slug="gone", origin="dataset", active=False))
    await session.commit()
    hn = raw(
        "h1",
        "Acme | Backend Engineer",
        None,
        "Apply: https://jobs.lever.co/Acme/1 or jobs.lever.co/gone/2",
        source="hn",
    )
    wwr = RawJob(
        "wwr",
        "w1",
        "https://boards.greenhouse.io/kestrel/jobs/1",
        "Marketing Lead",
        None,
        None,
        "see https://jobs.eu.lever.co/n26/x and jobs.lever.co/acme/3",
        None,
        None,
    )
    ats = raw("g1", "Backend Engineer", "Berlin", "Also hiring: https://jobs.ashbyhq.com/other", board=None)
    first = FakeSource("greenhouse", [])
    sources = [
        first,
        FakeSource("hn", [FetchBatch("hn", [hn])]),
        FakeSource("wwr", [FetchBatch("wwr", [wwr])]),
        FakeSource("greenhouse", [FetchBatch("greenhouse", [ats])]),
    ]
    report = await run_once(engine, session, sources, FakeLLM())
    assert report.details["boards"]["discovered"] == 3
    boards = await _all_boards(session)
    assert {k: (b.origin, b.host) for k, b in boards.items() if b.origin == "discovered"} == {
        ("lever", "Acme"): ("discovered", "global"),
        ("greenhouse", "kestrel"): ("discovered", "global"),
        ("lever", "n26"): ("discovered", "eu"),
    }  # Lever keeps the slug's case; 'acme' is the same board
    assert boards[("lever", "gone")].active is False and ("ashby", "other") not in boards
    assert first.contexts[0].boards == []  # discovered boards are fetched from the next run on
    await run_once(engine, session, [first], FakeLLM())
    assert {(b.ats, b.slug) for b in first.contexts[1].boards} == {
        ("lever", "Acme"),
        ("greenhouse", "kestrel"),
        ("lever", "n26"),
    }


def test_classification_values_leave_employment_type_null():
    from lighthouse.pipeline import run_stages

    values = run_stages._classification_values(relocation_cls())
    assert "employment_type" in values and values["employment_type"] is None


def test_llm_calls_count_only_billed_responses():
    ctx = run_stages.RunContext(run_id=1, now=None, llm=None, heartbeat=Beat())
    ctx.add_usage(LLMUsage(0, 0, 0.0, billed=False))
    assert ctx.llm_calls == 0
    ctx.add_usage(LLMUsage(10, 2, 0.5))
    assert (ctx.llm_calls, ctx.tokens_in, ctx.tokens_out) == (1, 10, 2)


def _gate_idx(profile):
    from lighthouse.matching.index import build_index

    return run_stages.Indexes(build_index([], {}), {profile.user_id: profile}, [], frozenset(), [], frozenset())


class _NullDB:
    async def execute(self, stmt, params=None):
        pass

    async def commit(self):
        pass


def _retried(job_id, location, description, remote_flag=None, gate_status="pending"):
    return run_stages.Candidate(
        job_id,
        "greenhouse",
        "Backend Engineer",
        None,
        location,
        remote_flag,
        (),
        "h",
        None,
        gate_status,
        {1},
        _description_z=zlib.compress(description.encode()),
    )


async def test_rejected_and_gate_failed_retried_candidates_drop_their_description():
    from lighthouse.pipeline.eligibility import UserProfile

    de = UserProfile(1, "BD", None, frozenset({"BD"}), (("DE", None),))
    rejected = _retried(1, "Paris, France", "Visa sponsorship offered.")
    failed = _retried(2, "Berlin, Germany", "Nothing special here.")
    passed = _retried(3, "Berlin, Germany", "Visa sponsorship offered.")
    ctx = run_stages.RunContext(run_id=1, now=None, llm=None, heartbeat=Beat())
    result = await run_stages.gate_candidates(_NullDB(), ctx, _gate_idx(de), [rejected, failed, passed])
    assert result == [passed]
    assert rejected._description is None and failed._description is None
    assert passed.description == "Visa sponsorship offered."


async def test_description_not_loaded_when_location_unknown_and_gate_known():
    from lighthouse.pipeline.eligibility import UserProfile

    de = UserProfile(1, "BD", None, frozenset({"BD"}), (("DE", None),))
    c = _retried(1, "Remote", "Work from anywhere.", remote_flag=True, gate_status="passed")
    ctx = run_stages.RunContext(run_id=1, now=None, llm=None, heartbeat=Beat())
    assert await run_stages.gate_candidates(_NullDB(), ctx, _gate_idx(de), [c]) == [c]
    assert c._description is None


# ─── Deferred descriptions (Greenhouse lists first, describes wanted jobs) ──


class DescribingSource(FakeSource):
    """A source whose jobs come without descriptions; `texts` maps source_job_id -> describe result."""

    def __init__(self, name: str, batches: list[FetchBatch], texts: dict[str, str | None], beat=None):
        super().__init__(name, batches)
        self.texts, self.beat = texts, beat
        self.described: list[str] = []
        self.beats_seen: list[int] = []

    async def describe(self, ctx, job):
        assert job.description is None and ctx is self.contexts[-1]
        self.described.append(job.source_job_id)
        if self.beat is not None:
            self.beats_seen.append(self.beat.count)
        return self.texts.get(job.source_job_id)


def deferred(job: RawJob, listing="L1") -> RawJob:
    return dataclasses.replace(job, description=None, listing_hash=listing)


def gh(*jobs, texts=None, **kw) -> DescribingSource:
    texts = {j.source_job_id: j.description for j in SCENARIO} if texts is None else texts
    return DescribingSource("greenhouse", [FetchBatch("greenhouse", list(jobs))], texts, **kw)


def gh_stats(report) -> dict:
    return report.details["sources"]["greenhouse"]


async def test_deferred_wanted_new_job_is_described_stored_and_classified(engine, session, fixed_now, users):
    src = gh(deferred(BERLIN), deferred(NURSE, "LN"))
    llm = FakeLLM()
    report = await run_once(engine, session, [src], llm)
    assert sorted(src.described) == ["1", "3"]
    berlin = await job_by_sid(session, "1")
    assert zlib.decompress(berlin.description_z).decode() == BERLIN.description
    assert berlin.content_hash == content_hash(BERLIN)  # same hash as the full listing gave before
    assert berlin.listing_hash == "L1" and (await job_by_sid(session, "3")).listing_hash == "LN"
    assert llm.classified_titles == {BERLIN.title, NURSE.title}
    assert await user_jobs(session, users["A"]) == {BERLIN.title}
    assert gh_stats(report) | {"seconds": 0} == {
        "fetched": 2,
        "new_or_changed": 2,
        "matched": 2,
        "errors": 0,
        "rate_limited": 0,
        "seconds": 0,
        "described": 2,
        "describe_errors": 0,
    }
    assert report.details["funnel"]["title_match"] == 2


async def test_deferred_unwanted_new_job_is_neither_described_nor_stored(engine, session, fixed_now, users):
    src = gh(deferred(MARKETING), deferred(DATA))  # Data Engineer: only the pending user C wants it
    report = await run_once(engine, session, [src], FakeLLM())
    assert src.described == []
    assert await session.scalar(select(func.count()).select_from(Job)) == 0
    assert report.details["funnel"]["new_or_changed"] == 2 and report.details["funnel"]["title_match"] == 0
    assert (gh_stats(report)["described"], gh_stats(report)["describe_errors"]) == (0, 0)


async def test_deferred_unwanted_known_job_is_touched_without_describe(engine, session, fixed_now, users):
    await run_once(engine, session, [gh(deferred(BERLIN))], FakeLLM())
    user = await session.get(User, users["A"])
    user.status = "suspended"
    await session.commit()
    job = await job_by_sid(session, "1")
    job.closed_at = fixed_now.now
    await session.commit()
    now = fixed_now.advance(days=1)
    src = gh(deferred(BERLIN, "L2"))
    report = await run_once(engine, session, [src], FakeLLM())
    job = await job_by_sid(session, "1")
    assert src.described == []
    assert (job.last_seen_at, job.closed_at, job.listing_hash) == (now, None, "L1")  # not re-fingerprinted
    assert report.details["funnel"]["unchanged"] == 1 and report.details["funnel"]["new_or_changed"] == 0


async def test_deferred_wanted_known_same_listing_is_unchanged_without_describe(engine, session, fixed_now, users):
    await run_once(engine, session, [gh(deferred(BERLIN), deferred(PARIS))], FakeLLM())
    now = fixed_now.advance(days=1)
    src = gh(deferred(BERLIN), deferred(PARIS))
    llm = FakeLLM()
    report = await run_once(engine, session, [src], llm)
    assert src.described == [] and llm.calls == 0
    funnel = report.details["funnel"]
    assert (funnel["unchanged"], funnel["new_or_changed"], funnel["title_match"]) == (2, 0, 0)
    assert (await job_by_sid(session, "1")).last_seen_at == now
    assert gh_stats(report)["described"] == 0


async def test_unchanged_deferred_job_reaches_a_user_approved_later(engine, session, fixed_now, users):
    await run_once(engine, session, [gh(deferred(BERLIN))], FakeLLM())
    late = await add_user(session, "late@x", "approved", "Backend Engineer", [("DE", "Berlin")], residence="EG")
    fixed_now.advance(days=1)
    src = gh(deferred(BERLIN))
    llm = FakeLLM()
    await run_once(engine, session, [src], llm)
    assert src.described == [] and llm.calls == 0
    assert await user_jobs(session, late) == {BERLIN.title}


async def test_deferred_known_new_listing_same_content_is_unchanged(engine, session, fixed_now, users):
    await run_once(engine, session, [gh(deferred(BERLIN))], FakeLLM())
    fixed_now.advance(days=1)
    src = gh(deferred(BERLIN, "L2"))
    llm = FakeLLM()
    report = await run_once(engine, session, [src], llm)
    job = await job_by_sid(session, "1")
    assert src.described == ["1"] and llm.calls == 0
    assert (job.listing_hash, job.cls_status, job.last_seen_at) == ("L2", "done", fixed_now.now)
    funnel = report.details["funnel"]
    assert (funnel["unchanged"], funnel["new_or_changed"]) == (1, 0)
    assert gh_stats(report)["described"] == 1
    src = gh(deferred(BERLIN, "L2"))
    await run_once(engine, session, [src], FakeLLM())
    assert src.described == []  # fingerprint stored: no request the next time


async def test_deferred_known_new_listing_changed_content_is_reclassified(engine, session, fixed_now, users):
    await run_once(engine, session, [gh(deferred(BERLIN))], FakeLLM())
    fixed_now.advance(days=1)
    text = "We offer visa sponsorship and relocation."
    src = gh(deferred(BERLIN, "L2"), texts={"1": text})
    llm = FakeLLM()
    report = await run_once(engine, session, [src], llm)
    job = await job_by_sid(session, "1")
    assert src.described == ["1"] and llm.calls == 1
    assert zlib.decompress(job.description_z).decode() == text and job.listing_hash == "L2"
    assert report.details["funnel"]["new_or_changed"] == 1 and gh_stats(report)["new_or_changed"] == 1


async def test_job_stored_before_deferral_is_described_once(engine, session, fixed_now, users):
    await run_once(engine, session, [FakeSource("greenhouse", [FetchBatch("greenhouse", [BERLIN])])], FakeLLM())
    assert (await job_by_sid(session, "1")).listing_hash is None  # full listings leave the fingerprint empty
    fixed_now.advance(days=1)
    src = gh(deferred(BERLIN))
    llm = FakeLLM()
    report = await run_once(engine, session, [src], llm)
    assert src.described == ["1"] and llm.calls == 0 and report.details["funnel"]["unchanged"] == 1
    assert (await job_by_sid(session, "1")).listing_hash == "L1"
    src = gh(deferred(BERLIN))
    await run_once(engine, session, [src], FakeLLM())
    assert src.described == []


async def test_describe_failure_skips_a_new_job_until_the_next_run(engine, session, fixed_now, users):
    src = gh(deferred(BERLIN), deferred(NURSE), texts={"3": NURSE.description})
    report = await run_once(engine, session, [src], FakeLLM())
    assert sorted(src.described) == ["1", "3"]
    assert set((await session.execute(select(Job.source_job_id))).scalars()) == {"3"}
    assert (gh_stats(report)["described"], gh_stats(report)["describe_errors"]) == (1, 1)
    assert gh_stats(report)["errors"] == 0  # the board itself was fine
    fixed_now.advance(days=1)
    src = gh(deferred(BERLIN), deferred(NURSE))
    await run_once(engine, session, [src], FakeLLM())
    assert src.described == ["1"] and (await job_by_sid(session, "1")).listing_hash == "L1"


async def test_describe_failure_keeps_a_known_job_open(engine, session, fixed_now, users):
    await run_once(engine, session, [gh(deferred(BERLIN))], FakeLLM())
    job = await job_by_sid(session, "1")
    job.closed_at = fixed_now.now
    await session.commit()
    now = fixed_now.advance(days=1)
    src = gh(deferred(BERLIN, "L2"), texts={})
    llm = FakeLLM()
    report = await run_once(engine, session, [src], llm)
    job = await job_by_sid(session, "1")
    assert src.described == ["1"] and llm.calls == 0
    assert (job.last_seen_at, job.closed_at, job.listing_hash, job.cls_status) == (now, None, "L1", "done")
    assert gh_stats(report)["describe_errors"] == 1


async def test_deferred_jobs_outside_lookback_or_purged_are_not_described(engine, session, fixed_now, users):
    old = dataclasses.replace(deferred(BERLIN), posted_at=fixed_now.now - timedelta(days=61))
    session.add(PurgedJob(source="greenhouse", source_job_id="3", purged_at=fixed_now.now))
    await session.commit()
    src = gh(old, deferred(NURSE))
    report = await run_once(engine, session, [src], FakeLLM())
    assert src.described == [] and report.details["funnel"]["new_or_changed"] == 0
    assert await session.scalar(select(func.count()).select_from(Job)) == 0


async def test_deferred_job_without_describe_capability_is_skipped(engine, session, fixed_now, users):
    src = FakeSource("greenhouse", [FetchBatch("greenhouse", [deferred(BERLIN)])])
    report = await run_once(engine, session, [src], FakeLLM())
    assert report.status == "ok"
    assert await session.scalar(select(func.count()).select_from(Job)) == 0
    assert "described" not in gh_stats(report)  # only sources that can describe report the counters


async def test_heartbeat_keeps_ticking_during_describes(engine, session, fixed_now, users, monkeypatch):
    monkeypatch.setattr(run_stages, "HEARTBEAT_SECONDS", 0)
    beat = Beat()
    jobs = [deferred(raw(str(i), f"Backend Engineer {i}", "Berlin, Germany")) for i in range(5)]
    src = gh(*jobs, texts={str(i): "Visa sponsorship." for i in range(5)}, beat=beat)
    await run_once(engine, session, [src], FakeLLM(), beat)
    assert len(src.described) == 5
    assert src.beats_seen == sorted(set(src.beats_seen))  # a heartbeat between every two describes


async def test_source_summary_log_counts_describes(engine, session, fixed_now, users, caplog):
    caplog.set_level(logging.INFO, logger="lighthouse.pipeline.run_stages")
    await run_once(engine, session, [gh(deferred(BERLIN), deferred(NURSE), texts={"1": "x"})], FakeLLM())
    (line,) = [r.getMessage() for r in caplog.records if r.getMessage().startswith("source greenhouse")]
    assert "1 described" in line and "1 describe errors" in line


async def test_deferred_tagged_job_regated_uses_the_stored_description(engine, session, fixed_now, users):
    untagged = raw("an2", "Backend Engineer", "Berlin", "Great team.", source="arbeitnow")
    src1 = DescribingSource("arbeitnow", [FetchBatch("arbeitnow", [deferred(untagged)])], {"an2": "Great team."})
    await run_once(engine, session, [src1], FakeLLM())
    assert (await job_by_sid(session, "an2", "arbeitnow")).cls_status == "skipped"
    tagged = deferred(dataclasses.replace(untagged, tags=("arbeitnow_visa",)))
    src2 = DescribingSource("arbeitnow", [FetchBatch("arbeitnow", [tagged])], {})
    llm = FakeLLM(script=[no_support_cls()])
    await run_once(engine, session, [src2], llm)
    job = await job_by_sid(session, "an2", "arbeitnow")
    assert src2.described == [] and llm.calls == 1 and (job.gate_status, job.cls_status) == ("passed", "done")
