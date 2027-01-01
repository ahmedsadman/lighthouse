import copy
import html
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
import respx

from lighthouse.sources.ashby import AshbySource
from lighthouse.sources.base import BoardRef, FetchContext, RawJob, html_to_text, within_lookback
from lighthouse.sources.greenhouse import GreenhouseSource
from lighthouse.sources.http import RateControl, host_limiter, make_client
from lighthouse.sources.lever import LeverSource

FIXTURES = Path(__file__).parent.parent / "fixtures"
NOW = datetime(2026, 12, 28, 9, 0, tzinfo=UTC)


def load(name):
    return json.loads((FIXTURES / name).read_text())


GH_URL = "https://boards-api.greenhouse.io/v1/boards/stripe/jobs"
ASHBY_URL = "https://api.ashbyhq.com/posting-api/job-board/openai"
LEVER_URL = "https://api.lever.co/v0/postings/palantir"
LEVER_EU_URL = "https://api.eu.lever.co/v0/postings/palantir"

CASES = {
    "greenhouse": dict(src=GreenhouseSource, slug="stripe", url=GH_URL, fixture="greenhouse_board.json"),
    "ashby": dict(src=AshbySource, slug="openai", url=ASHBY_URL, fixture="ashby_board.json"),
    "lever": dict(src=LeverSource, slug="palantir", url=LEVER_URL, fixture="lever_board.json"),
}


def items(ats, body):
    return body if ats == "lever" else body["jobs"]


async def run_source(ats, *, status=200, body=None, host="global"):
    case = CASES[ats]
    body = load(case["fixture"]) if body is None else body
    with respx.mock(assert_all_called=False) as mock:
        mock.get(url__startswith=case["url"]).respond(status, json=body if status == 200 else None)
        if ats == "lever":
            mock.get(url__startswith=LEVER_EU_URL).respond(status, json=body if status == 200 else None)
        async with make_client() as client:
            board = BoardRef(id=7, ats=ats, slug=case["slug"], host=host)
            ctx = FetchContext(client, [board], [], frozenset(), timedelta(days=30), NOW, "")
            return [b async for b in case["src"]().fetch(ctx)]


@pytest.mark.parametrize("ats", CASES)
async def test_skips_item_missing_title_or_url(ats):
    (batch,) = await run_source(ats)
    assert len(batch.jobs) == 3  # fixture has a 4th malformed item
    assert batch.complete is False  # a partial parse must never drive closure
    assert all(j.title and j.url for j in batch.jobs)


def clean_greenhouse() -> dict:
    """Greenhouse fixture without its deliberately malformed item."""
    body = load("greenhouse_board.json")
    body["jobs"] = [j for j in body["jobs"] if j.get("title")]
    return body


def clean_lever() -> list:
    return [j for j in load("lever_board.json") if j.get("text")]


async def test_fully_parsed_board_is_complete():
    (batch,) = await run_source("greenhouse", body=clean_greenhouse())
    assert batch.complete is True and len(batch.jobs) == 3


@pytest.mark.parametrize("ats", CASES)
async def test_404_board_not_complete(ats):
    (batch,) = await run_source(ats, status=404)
    assert (batch.complete, batch.status, batch.jobs, batch.board_id) == (False, 404, [], 7)


@pytest.mark.parametrize("ats", CASES)
async def test_500_not_complete(ats):
    (batch,) = await run_source(ats, status=500)
    assert (batch.complete, batch.status, batch.jobs) == (False, 500, [])
    assert batch.error


@pytest.mark.parametrize("ats", CASES)
async def test_transport_error_not_complete(ats):
    case = CASES[ats]
    with respx.mock() as mock:
        mock.get(url__startswith=case["url"]).mock(side_effect=httpx.ConnectTimeout("slow"))
        async with make_client() as client:
            ctx = FetchContext(
                client, [BoardRef(1, ats, case["slug"], "global")], [], frozenset(), timedelta(days=1), NOW, ""
            )
            (batch,) = [b async for b in case["src"]().fetch(ctx)]
    assert batch.complete is False and batch.error


@pytest.mark.parametrize("ats", CASES)
async def test_duplicate_ids_in_response_kept_once(ats):
    body = load(CASES[ats]["fixture"])
    lst = items(ats, body)
    lst.append(copy.deepcopy(lst[0]))
    (batch,) = await run_source(ats, body=body)
    ids = [j.source_job_id for j in batch.jobs]
    assert len(ids) == len(set(ids)) == 3


async def test_greenhouse_parses_jobs():
    (batch,) = await run_source("greenhouse")
    j = batch.jobs[0]
    assert (j.source, j.source_job_id, j.title, j.company) == (
        "greenhouse",
        "8332467",
        "Account Executive, AI Sales",
        "Stripe",
    )
    assert j.url == "https://stripe.com/jobs/search?gh_jid=8332467"
    assert j.location == "San Francisco, CA"
    assert j.remote_flag is None
    assert j.ats_board_id == 7
    assert j.posted_at == datetime(2026, 11, 6, 15, 32, 55, tzinfo=UTC)
    assert j.description is None  # deferred: fetched with `describe` only for jobs someone wants
    assert j.listing_hash and len(j.listing_hash) == 64


async def test_greenhouse_lists_without_content():
    with respx.mock() as mock:
        route = mock.get(url__startswith=GH_URL).respond(200, json=clean_greenhouse())
        async with make_client() as client:
            ctx = FetchContext(client, [BoardRef(7, "greenhouse", "stripe")], [], frozenset(), timedelta(days=30), NOW)
            (batch,) = [b async for b in GreenhouseSource().fetch(ctx)]
    assert str(route.calls.last.request.url) == GH_URL
    assert batch.complete and all(j.description is None for j in batch.jobs)


async def test_greenhouse_listing_hash_tracks_the_listing_fields():
    (base,) = await run_source("greenhouse", body=clean_greenhouse())
    first = base.jobs[0].listing_hash
    (again,) = await run_source("greenhouse", body=clean_greenhouse())
    assert again.jobs[0].listing_hash == first  # stable across fetches
    assert len({j.listing_hash for j in base.jobs}) == 3
    for field, value in [
        ("title", "Other title"),
        ("location", {"name": "Elsewhere"}),
        ("updated_at", "2026-12-30T00:00:00-05:00"),
        ("first_published", "2026-12-01T00:00:00Z"),
        ("absolute_url", "https://stripe.com/jobs/other"),
    ]:
        body = clean_greenhouse()
        body["jobs"][0][field] = value
        (batch,) = await run_source("greenhouse", body=body)
        assert batch.jobs[0].listing_hash != first, field
    body = clean_greenhouse()
    body["jobs"][0]["metadata"] = [{"id": 1, "value": "x"}]
    body["jobs"][0]["company_name"] = "Stripe, Inc."
    (batch,) = await run_source("greenhouse", body=body)
    assert batch.jobs[0].listing_hash == first  # other fields are not part of the fingerprint


GH_JOB_URL = "https://boards-api.greenhouse.io/v1/boards/stripe/jobs/8332467"


async def describe_job(**respond):
    (batch,) = await run_source("greenhouse", body=clean_greenhouse())
    job = batch.jobs[0]
    with respx.mock() as mock:
        route = mock.get(GH_JOB_URL).mock(**respond)
        async with make_client() as client:
            ctx = FetchContext(
                client,
                [BoardRef(3, "ashby", "x"), BoardRef(7, "greenhouse", "stripe")],
                [],
                frozenset(),
                timedelta(days=30),
                NOW,
            )
            text = await GreenhouseSource().describe(ctx, job)
    return text, route


async def test_greenhouse_describe_fetches_the_job_and_cleans_html():
    one = clean_greenhouse()["jobs"][0]
    text, route = await describe_job(return_value=httpx.Response(200, json=one))
    assert route.call_count == 1
    assert text.startswith("Who we are") and "<" not in text and "&lt;" not in text
    assert text == html_to_text(html.unescape(one["content"]))


async def test_greenhouse_describe_keeps_an_empty_description():
    text, _ = await describe_job(return_value=httpx.Response(200, json={"id": 8332467, "content": ""}))
    assert text == ""


@pytest.mark.parametrize(
    "respond",
    [
        dict(return_value=httpx.Response(404, json={"status": 404})),
        dict(return_value=httpx.Response(500)),
        dict(return_value=httpx.Response(200, json={"id": 8332467})),  # no content
        dict(return_value=httpx.Response(200, json={"id": 8332467, "content": None})),
        dict(return_value=httpx.Response(200, json=["not", "a", "job"])),
        dict(return_value=httpx.Response(200, content=b"<html>not json")),
        dict(side_effect=httpx.ConnectTimeout("slow")),
    ],
)
async def test_greenhouse_describe_failure_is_none(respond):
    text, route = await describe_job(**respond)
    assert text is None and route.called


async def test_greenhouse_describe_unknown_board_is_none():
    (batch,) = await run_source("greenhouse", body=clean_greenhouse())
    async with make_client() as client:
        ctx = FetchContext(client, [], [], frozenset(), timedelta(days=30), NOW)
        assert await GreenhouseSource().describe(ctx, batch.jobs[0]) is None


async def test_greenhouse_describe_is_paced_and_retried():
    waits: list[float] = []

    async def sleep(seconds):
        waits.append(seconds)

    one = clean_greenhouse()["jobs"][0]
    (batch,) = await run_source("greenhouse", body=clean_greenhouse())
    rate = RateControl(sleep=sleep, jitter=lambda: 0.0)
    with respx.mock() as mock:
        mock.get(GH_JOB_URL).mock(
            side_effect=[httpx.Response(429, headers={"Retry-After": "3"}), httpx.Response(200, json=one)]
        )
        async with make_client(rate=rate) as client:
            ctx = FetchContext(client, [BoardRef(7, "greenhouse", "stripe")], [], frozenset(), timedelta(days=30), NOW)
            text = await GreenhouseSource().describe(ctx, batch.jobs[0])
    assert text.startswith("Who we are") and 3.0 in waits


async def test_greenhouse_remote_location_sets_flag():
    body = load("greenhouse_board.json")
    body["jobs"][0]["location"] = {"name": "Remote - US"}
    (batch,) = await run_source("greenhouse", body=body)
    assert batch.jobs[0].remote_flag is True


async def test_greenhouse_falls_back_to_updated_at_and_slug_company():
    body = load("greenhouse_board.json")
    body["jobs"][0].pop("first_published")
    body["jobs"][0].pop("company_name")
    (batch,) = await run_source("greenhouse", body=body)
    assert batch.jobs[0].posted_at == datetime(2026, 12, 15, 22, 31, 50, tzinfo=UTC)
    assert batch.jobs[0].company == "Stripe"


async def test_ashby_parses_jobs():
    (batch,) = await run_source("ashby")
    j = batch.jobs[0]
    assert j.source_job_id == "8fb1615c-34bf-47c4-a1d1-b7b2f836bbd3"
    assert j.title == "Technical Program Manager, Compute Infrastructure"
    assert j.url == "https://jobs.ashbyhq.com/openai/8fb1615c-34bf-47c4-a1d1-b7b2f836bbd3"
    assert j.location == "San Francisco"
    assert j.company == "Openai"
    assert j.remote_flag is False  # workplaceType Hybrid wins over isRemote
    assert j.posted_at == datetime(2026, 11, 5, 2, 20, 2, 702000, tzinfo=UTC)
    assert j.description.startswith("ABOUT THE TEAM")
    assert batch.jobs[1].remote_flag is None


async def test_ashby_remote_and_html_fallback():
    body = load("ashby_board.json")
    body["jobs"][0]["workplaceType"] = "Remote"
    body["jobs"][1].pop("descriptionPlain")
    body["jobs"][1]["descriptionHtml"] = "<p>Hello</p><ul><li>One</li><li>Two</li></ul>"
    body["jobs"][2]["isRemote"] = True
    body["jobs"][2].pop("workplaceType", None)
    (batch,) = await run_source("ashby", body=body)
    assert batch.jobs[0].remote_flag is True
    assert batch.jobs[1].description == "Hello\n- One\n- Two"
    assert batch.jobs[2].remote_flag is True


async def test_lever_parses_jobs():
    (batch,) = await run_source("lever")
    j = batch.jobs[0]
    assert j.source_job_id == "6ed76ce8-4156-4b60-b120-403538bd66cd"
    assert j.title == "Administrative Business Partner"
    assert j.url == "https://jobs.lever.co/palantir/6ed76ce8-4156-4b60-b120-403538bd66cd"
    assert j.location == "Singapore, Singapore"
    assert j.remote_flag is False
    assert j.posted_at == datetime.fromtimestamp(1786469891368 / 1000, tz=UTC)
    assert "Palantir builds" in j.description
    assert "- Provide administrative support" in j.description  # from lists
    assert batch.detected_host is None


async def test_lever_remote_workplace():
    body = load("lever_board.json")
    body[0]["workplaceType"] = "remote"
    (batch,) = await run_source("lever", body=body)
    assert batch.jobs[0].remote_flag is True


@pytest.mark.parametrize(
    ("ats", "field", "bad"),
    [
        ("greenhouse", "first_published", "not-a-date"),
        ("ashby", "publishedAt", "not-a-date"),
        ("lever", "createdAt", "garbage"),
    ],
)
async def test_unparseable_date_becomes_none(ats, field, bad):
    body = load(CASES[ats]["fixture"])
    items(ats, body)[0][field] = bad
    if ats == "greenhouse":
        items(ats, body)[0]["updated_at"] = bad
    (batch,) = await run_source(ats, body=body)
    assert batch.jobs[0].posted_at is None
    assert len(batch.jobs) == 3


@pytest.mark.parametrize(
    ("ats", "field", "value"),
    [
        ("greenhouse", "first_published", "2027-06-01T00:00:00+00:00"),
        ("ashby", "publishedAt", "2027-06-01T00:00:00+00:00"),
        ("lever", "createdAt", int(datetime(2027, 6, 1, tzinfo=UTC).timestamp() * 1000)),
    ],
)
async def test_future_date_becomes_none(ats, field, value):
    body = load(CASES[ats]["fixture"])
    items(ats, body)[0][field] = value
    (batch,) = await run_source(ats, body=body)
    assert batch.jobs[0].posted_at is None


async def test_lever_eu_fallback_sets_detected_host():
    with respx.mock() as mock:
        mock.get(url__startswith=LEVER_URL).respond(404)
        eu = mock.get(url__startswith=LEVER_EU_URL).respond(200, json=clean_lever())
        async with make_client() as client:
            ctx = FetchContext(
                client, [BoardRef(3, "lever", "palantir", "global")], [], frozenset(), timedelta(days=1), NOW, ""
            )
            (batch,) = [b async for b in LeverSource().fetch(ctx)]
    assert eu.called
    assert (batch.complete, batch.detected_host, len(batch.jobs)) == (True, "eu", 3)


async def test_lever_eu_board_goes_straight_to_eu():
    with respx.mock(assert_all_called=False) as mock:
        glob = mock.get(url__startswith=LEVER_URL).respond(200, json=[])
        mock.get(url__startswith=LEVER_EU_URL).respond(404)
        async with make_client() as client:
            ctx = FetchContext(
                client, [BoardRef(3, "lever", "palantir", "eu")], [], frozenset(), timedelta(days=1), NOW, ""
            )
            (batch,) = [b async for b in LeverSource().fetch(ctx)]
    assert not glob.called
    assert (batch.complete, batch.status, batch.detected_host) == (False, 404, None)


async def test_lever_both_hosts_404_not_complete():
    with respx.mock() as mock:
        mock.get(url__startswith=LEVER_URL).respond(404)
        mock.get(url__startswith=LEVER_EU_URL).respond(404)
        async with make_client() as client:
            ctx = FetchContext(
                client, [BoardRef(3, "lever", "palantir", "global")], [], frozenset(), timedelta(days=1), NOW, ""
            )
            (batch,) = [b async for b in LeverSource().fetch(ctx)]
    assert (batch.complete, batch.status, batch.detected_host) == (False, 404, None)


async def test_multiple_boards_yield_one_batch_each_and_only_own_ats():
    with respx.mock() as mock:
        mock.get(url__startswith="https://boards-api.greenhouse.io/v1/boards/a/").respond(200, json=clean_greenhouse())
        mock.get(url__startswith="https://boards-api.greenhouse.io/v1/boards/b/").respond(500)
        async with make_client() as client:
            boards = [
                BoardRef(1, "greenhouse", "a", "global"),
                BoardRef(2, "greenhouse", "b", "global"),
                BoardRef(3, "ashby", "x", "global"),
            ]
            ctx = FetchContext(client, boards, [], frozenset(), timedelta(days=1), NOW, "")
            batches = {b.board_id: b async for b in GreenhouseSource().fetch(ctx)}
    assert set(batches) == {1, 2}
    assert batches[1].complete and not batches[2].complete


def _job(posted_at):
    return RawJob("s", "1", "u", "t", None, None, "", posted_at, None)


def test_lookback_drops_old_dated_postings():
    lookback = timedelta(days=30)
    assert within_lookback(_job(None), NOW, lookback)
    assert within_lookback(_job(NOW - timedelta(days=29)), NOW, lookback)
    assert within_lookback(_job(NOW - lookback), NOW, lookback)
    assert not within_lookback(_job(NOW - timedelta(days=31)), NOW, lookback)


def test_html_to_text_keeps_paragraph_and_list_breaks():
    text = html_to_text(
        "<h2>Title</h2><p>First &amp; second</p><p>Para<br>two</p><ul><li>a</li><li>b</li></ul><script>x()</script>"
    )
    assert text == "Title\nFirst & second\nPara\ntwo\n- a\n- b"


async def test_host_limiter_is_shared_per_host_and_bounded():
    assert host_limiter("h.example") is host_limiter("h.example")
    assert host_limiter("h.example") is not host_limiter("o.example")
    sem = host_limiter("h.example")
    for _ in range(8):
        await sem.acquire()
    assert sem.locked()  # a 9th concurrent request would wait
    for _ in range(8):
        sem.release()


@pytest.mark.parametrize("ats", CASES)
async def test_invalid_json_and_unexpected_shape_are_incomplete(ats):
    case = CASES[ats]
    for kwargs in ({"content": b"<html>nope"}, {"json": {"unexpected": 1} if ats != "lever" else {"x": 1}}):
        with respx.mock(assert_all_called=False) as mock:
            mock.get(url__startswith=case["url"]).respond(200, **kwargs)
            async with make_client() as client:
                ctx = FetchContext(
                    client, [BoardRef(1, ats, case["slug"], "global")], [], frozenset(), timedelta(days=1), NOW, ""
                )
                (batch,) = [b async for b in case["src"]().fetch(ctx)]
        assert batch.complete is False and batch.error and batch.jobs == []


async def test_unexpected_exception_in_one_board_does_not_lose_others(monkeypatch):
    orig = GreenhouseSource._fetch_board

    async def fetch_board(self, ctx, board):
        if board.slug == "a":
            raise TypeError("board-level failure")
        return await orig(self, ctx, board)

    monkeypatch.setattr(GreenhouseSource, "_fetch_board", fetch_board)
    with respx.mock() as mock:
        mock.get(url__startswith="https://boards-api.greenhouse.io/v1/boards/b/").respond(200, json=clean_greenhouse())
        async with make_client() as client:
            boards = [BoardRef(1, "greenhouse", "a", "global"), BoardRef(2, "greenhouse", "b", "global")]
            ctx = FetchContext(client, boards, [], frozenset(), timedelta(days=1), NOW, "")
            batches = {b.board_id: b async for b in GreenhouseSource().fetch(ctx)}
    assert not batches[1].complete and "TypeError" in batches[1].error
    assert batches[2].complete and len(batches[2].jobs) == 3


async def test_exploding_item_is_skipped_and_board_incomplete():
    body = load("lever_board.json")
    body[1]["lists"] = 5  # malformed
    body[2]["categories"] = "oops"
    (batch,) = await run_source("lever", body=body)
    assert batch.complete is False
    assert body[0]["id"] in {j.source_job_id for j in batch.jobs}
    assert len(batch.jobs) >= 2


async def test_item_raising_in_parse_is_skipped(monkeypatch):
    real = AshbySource._parse

    def parse(self, item, board, ctx):
        if isinstance(item, dict) and item.get("title") == "Research Engineer":
            raise RuntimeError("boom")
        return real(self, item, board, ctx)

    monkeypatch.setattr(AshbySource, "_parse", parse)
    (batch,) = await run_source("ashby")
    assert batch.complete is False
    assert [j.title for j in batch.jobs] == [
        "Technical Program Manager, Compute Infrastructure",
        "Researcher, Safety Training",
    ]


async def test_lever_location_joins_all_locations_deduped():
    body = load("lever_board.json")
    body[0]["categories"] = {"location": "London", "allLocations": ["London", "Paris", "Berlin"]}
    (batch,) = await run_source("lever", body=body)
    assert batch.jobs[0].location == "London; Paris; Berlin"


async def test_board_rate_limit_is_retried_then_reported_as_429():
    waits: list[float] = []

    async def sleep(seconds):
        waits.append(seconds)

    rate = RateControl(sleep=sleep, jitter=lambda: 0.0)
    with respx.mock() as mock:
        mock.get(url__startswith="https://boards-api.greenhouse.io/v1/boards/a/").mock(
            side_effect=[
                httpx.Response(429, headers={"Retry-After": "4"}),
                httpx.Response(200, json=clean_greenhouse()),
            ]
        )
        mock.get(url__startswith="https://boards-api.greenhouse.io/v1/boards/b/").respond(429)
        async with make_client(rate=rate) as client:
            boards = [BoardRef(1, "greenhouse", "a", "global"), BoardRef(2, "greenhouse", "b", "global")]
            ctx = FetchContext(client, boards, [], frozenset(), timedelta(days=1), NOW, "")
            batches = {b.board_id: b async for b in GreenhouseSource().fetch(ctx)}
    assert batches[1].complete and len(batches[1].jobs) == 3
    assert (batches[2].complete, batches[2].status, batches[2].error) == (False, 429, "HTTP 429")
    assert 4.0 in waits and {2.0, 4.0, 8.0} <= set(waits)
