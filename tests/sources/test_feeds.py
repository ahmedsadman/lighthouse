import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
import respx

from lighthouse.sources.arbeitnow import ArbeitnowSource
from lighthouse.sources.base import FetchContext
from lighthouse.sources.himalayas import HimalayasSource
from lighthouse.sources.hn import HNSource
from lighthouse.sources.http import RateControl, make_client
from lighthouse.sources.wwr import WWRSource

FIXTURES = Path(__file__).parent.parent / "fixtures"
NOW = datetime(2026, 12, 28, 9, 0, tzinfo=UTC)

HIM = "https://himalayas.app/jobs/api/search"
ARB = "https://www.arbeitnow.com/api/job-board-api"
HN_SEARCH = "https://hn.algolia.com/api/v1/search_by_date"
HN_ITEM = "https://hn.algolia.com/api/v1/items/"
WWR = "https://weworkremotely.com/remote-jobs.rss"


class FakeSleep:
    """Records requested pauses instead of sleeping."""

    def __init__(self):
        self.calls: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.calls.append(seconds)


def arbeitnow(sleep=None) -> ArbeitnowSource:
    return ArbeitnowSource(sleep=sleep or FakeSleep())


def load(name):
    return json.loads((FIXTURES / name).read_text())


async def run(source, *, titles=(), countries=(), key="", residences=(), rate=None):
    async with make_client(rate=rate) as client:
        ctx = FetchContext(
            client,
            [],
            list(titles),
            frozenset(countries),
            timedelta(days=30),
            NOW,
            key,
            residence_countries=frozenset(residences),
        )
        return [b async for b in source.fetch(ctx)]


async def test_himalayas_one_request_per_distinct_title():
    with respx.mock() as mock:
        route = mock.get(url__startswith=HIM).respond(200, json=load("himalayas.json"))
        batches = await run(HimalayasSource(), titles=["backend engineer", "data engineer"], countries=["DE"])
    assert route.call_count == 2 * (1 + 1)
    queries = {(r.request.url.params["q"], r.request.url.params.get("country")) for r in route.calls}
    assert queries == {(t, c) for t in ("backend engineer", "data engineer") for c in ("DE", None)}
    (batch,) = batches
    assert batch.complete is False and batch.error is None
    assert len(batch.jobs) == 3  # merged by id across identical responses
    job = batch.jobs[0]
    assert job.source == "himalayas" and job.remote_flag is True and job.company and job.posted_at


async def test_himalayas_key_header_only_when_set_and_request_cap():
    with respx.mock() as mock:
        route = mock.get(url__startswith=HIM).respond(200, json=load("himalayas.json"))
        await run(HimalayasSource(), titles=[f"t{i}" for i in range(50)], countries=["DE"], key="k3y")
        assert route.call_count == 60
        assert all(r.request.headers["authorization"] == "Bearer k3y" for r in route.calls)
        route.reset()
        await run(HimalayasSource(), titles=["a"])
        assert "authorization" not in route.calls[0].request.headers


def _page(n, ids):
    return {"limit": 2, "jobs": [dict(load("himalayas.json")["jobs"][0], guid=f"g{i}") for i in ids]}


async def test_himalayas_paginates_until_short_page():
    with respx.mock() as mock:
        route = mock.get(url__startswith=HIM).mock(
            side_effect=lambda r: httpx.Response(
                200, json=_page(0, [1, 2] if r.url.params.get("page") in (None, "1") else [3])
            )
        )
        (batch,) = await run(HimalayasSource(), titles=["a"])
    assert route.call_count == 2
    assert {j.source_job_id for j in batch.jobs} == {"g1", "g2", "g3"}


async def test_himalayas_cap_is_breadth_first():
    with respx.mock() as mock:
        route = mock.get(url__startswith=HIM).mock(side_effect=lambda r: httpx.Response(200, json=_page(0, [1, 2])))
        await run(HimalayasSource(), titles=[f"t{i}" for i in range(20)], countries=["DE"])  # 40 queries
    pages = [r.request.url.params.get("page", "1") for r in route.calls]
    assert len(pages) == 60
    assert pages == ["1"] * 40 + ["2"] * 20


def _queries(route):
    return [
        (r.request.url.params["q"], r.request.url.params.get("country"), r.request.url.params.get("page", "1"))
        for r in route.calls
    ]


async def test_himalayas_worldwide_page_one_for_every_title_first():
    titles = [f"title{i} engineer" for i in range(70)]
    with respx.mock() as mock:
        route = mock.get(url__startswith=HIM).respond(200, json=_page(0, [1, 2]))
        await run(HimalayasSource(), titles=titles, countries=["DE"], residences=["BD"])
    made = _queries(route)
    assert len(made) == 60 and all(c is None and p == "1" for _, c, p in made)


async def test_himalayas_countries_round_robin_residence_first():
    titles = [f"title{i} engineer" for i in range(20)]
    with respx.mock() as mock:
        route = mock.get(url__startswith=HIM).respond(200, json=_page(0, [1, 2]))
        await run(HimalayasSource(), titles=titles, countries=["DE", "NL"], residences=["BD"])
    made = set(_queries(route))
    assert len(made) == 60
    # 20 worldwide + every title's residence-country query + every title's first target country (DE)
    assert made == (
        {(t, None, "1") for t in titles} | {(t, "BD", "1") for t in titles} | {(t, "DE", "1") for t in titles}
    )


async def test_himalayas_further_pages_after_all_first_pages():
    titles = ["a engineer", "b engineer"]
    with respx.mock() as mock:
        route = mock.get(url__startswith=HIM).respond(200, json=_page(0, [1, 2]))
        await run(HimalayasSource(), titles=titles, countries=["DE"], residences=["BD"])
    pages = [p for _, _, p in _queries(route)]
    assert pages == ["1"] * 6 + ["2"] * 6 + ["3"] * 6 + ["4"] * 6 + ["5"] * 6
    first = set(_queries(route)[:6])
    assert first == {(t, c, "1") for t in titles for c in (None, "BD", "DE")}


async def test_himalayas_titles_deduped_by_normalized_form():
    with respx.mock() as mock:
        route = mock.get(url__startswith=HIM).respond(200, json=load("himalayas.json"))
        await run(HimalayasSource(), titles=["Senior Backend Engineer", "backend engineer", "Back-end Engineer"])
    assert [q for q, _, _ in _queries(route)] == ["backend engineer"]


async def test_arbeitnow_visa_tag_applied_and_merged():
    with respx.mock() as mock:
        mock.get(f"{ARB}?visa_sponsorship=true&page=2").respond(200, json={"data": [], "links": {"next": None}})
        mock.get(f"{ARB}?visa_sponsorship=true").respond(200, json=load("arbeitnow_visa.json"))
        mock.get(ARB).respond(200, json=load("arbeitnow.json"))
        (batch,) = await run(arbeitnow())
    by_id = {j.source_job_id: j for j in batch.jobs}
    visa_slugs = [d["slug"] for d in load("arbeitnow_visa.json")["data"]]
    assert set(by_id) == {*visa_slugs, "general-only-job-1"}
    assert all(by_id[s].tags == ("arbeitnow_visa",) for s in visa_slugs)  # overlap keeps the tag
    general = by_id["general-only-job-1"]
    assert general.tags == () and general.remote_flag is True
    assert batch.complete is False and batch.error is None
    assert "<" not in by_id[visa_slugs[0]].description


async def test_arbeitnow_pagination_stops_after_20_pages():
    page = {"data": [], "links": {"next": f"{ARB}?page=2"}}
    with respx.mock() as mock:
        route = mock.get(url__startswith=ARB).respond(200, json=page)
        await run(arbeitnow())
    assert route.call_count == 40  # 20 pages per feed


async def test_arbeitnow_pauses_about_a_second_between_page_requests():
    sleep = FakeSleep()
    with respx.mock() as mock:
        mock.get(f"{ARB}?visa_sponsorship=true&page=2").respond(200, json={"data": [], "links": {"next": None}})
        mock.get(f"{ARB}?visa_sponsorship=true").respond(200, json=load("arbeitnow_visa.json"))
        mock.get(ARB).respond(200, json=load("arbeitnow.json"))
        await run(arbeitnow(sleep))
    assert sleep.calls == [1.0, 1.0]  # 3 requests, a pause between each (none before the first)


def _arb_429(retry_after=None):
    return httpx.Response(429, headers={} if retry_after is None else {"Retry-After": retry_after})


def unpaced(sleep: FakeSleep) -> RateControl:
    """The shared retry policy without per-host pacing, so `sleep` records only the 429 waits."""
    return RateControl(sleep=sleep, jitter=lambda: 0.0, min_interval=0.0, host_intervals={}, max_interval=0.0)


@pytest.mark.parametrize("header, wait", [("2", 2.0), ("120", 30.0), (None, 2.0), ("soon", 5.0), ("-3", 0.0)])
async def test_arbeitnow_429_uses_the_shared_retry(header, wait):
    pause, retry = FakeSleep(), FakeSleep()
    with respx.mock() as mock:
        visa = mock.get(f"{ARB}?visa_sponsorship=true").mock(
            side_effect=[_arb_429(header), httpx.Response(200, json={"data": [], "links": {}})]
        )
        mock.get(ARB).respond(200, json=load("arbeitnow.json"))
        (batch,) = await run(arbeitnow(pause), rate=unpaced(retry))
    assert visa.call_count == 2 and batch.error is None and batch.jobs
    assert retry.calls == [wait]  # Retry-After (capped) or the first backoff step
    assert pause.calls == [1.0]  # the page pause is kept


async def test_arbeitnow_gives_up_after_three_429_retries_and_keeps_jobs():
    pause, retry = FakeSleep(), FakeSleep()
    with respx.mock() as mock:
        mock.get(f"{ARB}?visa_sponsorship=true").respond(
            200, json={**load("arbeitnow_visa.json"), "links": {"next": f"{ARB}?visa_sponsorship=true&page=2"}}
        )
        page2 = mock.get(f"{ARB}?visa_sponsorship=true&page=2").mock(return_value=_arb_429("1"))
        mock.get(ARB).mock(return_value=_arb_429("1"))
        (batch,) = await run(arbeitnow(pause), rate=unpaced(retry))
    assert page2.call_count == 4  # first try + 3 retries
    assert batch.error == "HTTP 429" and batch.status == 429
    assert {j.source_job_id for j in batch.jobs} == {d["slug"] for d in load("arbeitnow_visa.json")["data"]}
    assert pause.calls == [1.0, 1.0]  # before page 2 and before the second feed
    assert retry.calls == [1.0] * 6  # 3 waits per rate-limited page


def test_arbeitnow_default_sleep_is_asyncio_sleep():
    import asyncio

    assert ArbeitnowSource()._sleep is asyncio.sleep


def mock_hn(mock):
    mock.get(url__startswith=HN_SEARCH).respond(200, json=load("hn_search.json"))
    mock.get(HN_ITEM + "50716606").respond(200, json=load("hn_item.json"))
    mock.get(HN_ITEM + "50338728").respond(200, json={"children": []})


async def test_hn_comment_becomes_job_with_full_text():
    with respx.mock() as mock:
        mock_hn(mock)
        batches = await run(HNSource())
    jobs = [j for b in batches for j in b.jobs]
    assert len(batches) == 2 and all(b.complete is False for b in batches)  # Dec + Nov stories only
    acme = next(j for j in jobs if j.source_job_id == "50716700")
    assert acme.title == "Acme | Senior Backend Engineer | Berlin, Germany | REMOTE or ONSITE | Visa sponsorship"
    assert "We build rockets & use Python." in acme.description and "https://acme.example/jobs" in acme.description
    assert acme.url == "https://news.ycombinator.com/item?id=50716700"
    assert acme.posted_at == datetime(2026, 12, 1, 17, 0, tzinfo=UTC)
    assert acme.company is None and acme.location is None and acme.remote_flag is None


async def test_hn_deleted_comment_skipped():
    with respx.mock() as mock:
        mock_hn(mock)
        batches = await run(HNSource())
    ids = {j.source_job_id for b in batches for j in b.jobs}
    assert ids == {"50716700", "50716703"}  # deleted, blank and nested replies dropped


EMPTY_RSS = b'<?xml version="1.0"?><rss version="2.0"><channel><title>x</title></channel></rss>'
WWR_CATEGORIES = "https://weworkremotely.com/categories/"


def mock_wwr(mock, programming=None):
    mock.get(WWR).respond(200, content=(FIXTURES / "wwr.xml").read_bytes())
    if programming is not None:
        mock.get(f"{WWR_CATEGORIES}remote-programming-jobs.rss").mock(return_value=programming)
    return mock.get(url__startswith=WWR_CATEGORIES).respond(200, content=EMPTY_RSS)


async def test_wwr_fetches_main_and_category_feeds_merged_by_guid():
    programming = httpx.Response(200, content=(FIXTURES / "wwr_programming.xml").read_bytes())
    with respx.mock() as mock:
        others = mock_wwr(mock, programming)
        (batch,) = await run(WWRSource())
    requested = {str(r.request.url) for r in others.calls}
    assert requested == {
        f"{WWR_CATEGORIES}{slug}.rss"
        for slug in (
            "remote-devops-sysadmin-jobs",
            "remote-full-stack-programming-jobs",
            "remote-back-end-programming-jobs",
            "remote-front-end-programming-jobs",
            "remote-design-jobs",
            "remote-product-jobs",
            "remote-customer-support-jobs",
            "remote-sales-and-marketing-jobs",
        )
    }
    assert batch.error is None and batch.complete is False
    ids = [j.source_job_id for j in batch.jobs]
    assert len(ids) == len(set(ids)) == 4
    assert "https://weworkremotely.com/remote-jobs/kestrel-pay-backend-engineer-go" in ids
    lemon = next(j for j in batch.jobs if "lemon-io" in j.source_job_id)
    assert "Same posting" not in lemon.description  # main feed's copy kept (first seen)


async def test_wwr_failing_category_keeps_other_feeds():
    with respx.mock() as mock:
        mock_wwr(mock, httpx.Response(503))
        (batch,) = await run(WWRSource())
    assert len(batch.jobs) == 3 and batch.error and "503" in batch.error


async def test_wwr_parses_items():
    with respx.mock() as mock:
        mock_wwr(mock)
        (batch,) = await run(WWRSource())
    assert batch.complete is False and batch.error is None
    first, _, plain = batch.jobs
    assert (first.company, first.title) == ("SerpNames.com", "Marketing Partner – Facebook & Google Ads")
    assert first.remote_flag is True and "<" not in first.description
    assert first.posted_at == datetime(2026, 12, 28, 12, 40, 32, tzinfo=UTC)
    assert first.source_job_id.startswith("https://weworkremotely.com/remote-jobs/")
    assert plain.company is None and plain.title == "Plain Title No Colon" and plain.description == "Hello"


@pytest.mark.parametrize("source", [HimalayasSource(), arbeitnow(), HNSource(), WWRSource()])
async def test_feed_http_error_yields_error_batch_and_no_raise(source):
    with respx.mock() as mock:
        mock.get(url__regex=r".*").respond(500)
        batches = await run(source, titles=["x"])
    assert len(batches) == 1 and batches[0].error and batches[0].jobs == []
    with respx.mock() as mock:
        mock.get(url__regex=r".*").mock(side_effect=httpx.ConnectError("boom"))
        batches = await run(source, titles=["x"])
    assert len(batches) == 1 and batches[0].error
