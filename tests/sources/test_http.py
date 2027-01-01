"""Shared HTTP layer: Retry-After parsing, 429/503 retries with backoff, and per-host pacing."""

from datetime import UTC, datetime, timedelta
from email.utils import format_datetime

import httpx
import pytest
import respx

from lighthouse.sources import http
from lighthouse.sources.http import (
    RateControl,
    get_response,
    host_limiter,
    make_client,
    retry_after_seconds,
    stream_response,
)

URL = "https://api.example.com/x"
HOST = "api.example.com"


class FakeTime:
    """Monotonic clock that only moves when something sleeps on it."""

    def __init__(self):
        self.now = 1000.0
        self.sleeps: list[float] = []

    def clock(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(round(seconds, 6))
        self.now += seconds


def rate(t: FakeTime, **kw) -> RateControl:
    kw.setdefault("jitter", lambda: 0.0)
    return RateControl(sleep=t.sleep, clock=t.clock, **kw)


# ─── Retry-After ────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "header, wait",
    [
        ("2", 2.0),
        (" 7 ", 7.0),
        ("1.5", 1.5),
        ("120", 30.0),
        (None, 5.0),
        ("", 5.0),
        ("soon", 5.0),
        ("-3", 0.0),
        ("nan", 5.0),
        ("NaN", 5.0),
        ("inf", 30.0),
        ("-inf", 0.0),
    ],
)
def test_retry_after_seconds_parses_clamps_and_defaults(header, wait):
    assert retry_after_seconds(header) == wait


def test_retry_after_accepts_http_dates():
    soon = format_datetime(datetime.now(UTC) + timedelta(seconds=12), usegmt=True)
    assert 9 <= retry_after_seconds(soon) <= 12
    assert retry_after_seconds(format_datetime(datetime.now(UTC) + timedelta(hours=1), usegmt=True)) == 30.0
    assert retry_after_seconds(format_datetime(datetime.now(UTC) - timedelta(hours=1), usegmt=True)) == 0.0


# ─── Retries ────────────────────────────────────────────────────────────


async def fetch(rc: RateControl, responses: list[httpx.Response], url: str = URL, host: str = HOST):
    with respx.mock() as mock:
        route = mock.get(url).mock(side_effect=responses)
        async with make_client(rate=rc) as client:
            resp = await get_response(client, host, url)
    return resp, route


async def test_429_is_retried_after_retry_after():
    t = FakeTime()
    resp, route = await fetch(rate(t), [httpx.Response(429, headers={"Retry-After": "3"}), httpx.Response(200)])
    assert resp.status_code == 200 and route.call_count == 2
    assert t.sleeps == [3.0]


async def test_retry_after_is_capped():
    t = FakeTime()
    resp, _ = await fetch(rate(t), [httpx.Response(429, headers={"Retry-After": "600"}), httpx.Response(200)])
    assert resp.status_code == 200 and t.sleeps == [30.0]


async def test_without_retry_after_backs_off_exponentially_then_returns_the_error_response():
    t = FakeTime()
    resp, route = await fetch(rate(t), [httpx.Response(429)] * 4)
    assert resp.status_code == 429 and route.call_count == 4  # first try + 3 retries
    assert t.sleeps == [2.0, 4.0, 8.0]


async def test_backoff_has_jitter():
    t = FakeTime()
    await fetch(rate(t, jitter=lambda: 1.0), [httpx.Response(503)] * 4)
    assert t.sleeps == [2.5, 5.0, 10.0]  # up to +25%


async def test_503_is_retried():
    t = FakeTime()
    resp, route = await fetch(rate(t), [httpx.Response(503), httpx.Response(200)])
    assert resp.status_code == 200 and route.call_count == 2 and t.sleeps == [2.0]


@pytest.mark.parametrize("status", [200, 404, 410, 500])
async def test_other_statuses_are_not_retried(status):
    t = FakeTime()
    resp, route = await fetch(rate(t), [httpx.Response(status)])
    assert resp.status_code == status and route.call_count == 1 and t.sleeps == []


async def test_transport_errors_still_raise():
    with respx.mock() as mock:
        mock.get(URL).mock(side_effect=httpx.ConnectError("boom"))
        async with make_client(rate=rate(FakeTime())) as client:
            with pytest.raises(httpx.ConnectError):
                await get_response(client, HOST, URL)


# ─── Pacing ─────────────────────────────────────────────────────────────


async def test_requests_to_one_host_are_spaced_by_the_minimum_interval():
    t = FakeTime()
    rc = rate(t)
    with respx.mock() as mock:
        mock.get(url__startswith="https://").respond(200)
        async with make_client(rate=rc) as client:
            await get_response(client, HOST, URL)
            await get_response(client, HOST, URL)
            await get_response(client, "other.example.com", "https://other.example.com/")  # own schedule
            t.now += 10  # a long gap: no wait needed
            await get_response(client, HOST, URL)
    assert t.sleeps == [http.MIN_INTERVAL]
    assert http.MIN_INTERVAL == 0.25


def test_greenhouse_has_a_slower_minimum_interval():
    rc = rate(FakeTime())
    assert rc.interval("boards-api.greenhouse.io") > rc.interval(HOST) == http.MIN_INTERVAL


async def test_429_doubles_the_host_interval_up_to_the_cap_and_successes_decay_it():
    t = FakeTime()
    rc = rate(t, retries=0)
    with respx.mock() as mock:
        route = mock.get(URL).respond(429)
        async with make_client(rate=rc) as client:
            intervals = []
            for _ in range(7):
                await get_response(client, HOST, URL)
                intervals.append(rc.interval(HOST))
            assert intervals == [0.5, 1.0, 2.0, 4.0, 5.0, 5.0, 5.0]
            route.respond(200)
            await get_response(client, HOST, URL)
            assert 4.0 < rc.interval(HOST) < 5.0  # decays slowly
            for _ in range(200):
                await get_response(client, HOST, URL)
            assert rc.interval(HOST) == http.MIN_INTERVAL  # never below the minimum


async def test_slowed_host_paces_later_requests():
    t = FakeTime()
    rc = rate(t)
    with respx.mock() as mock:
        mock.get(URL).mock(
            side_effect=[httpx.Response(429, headers={"Retry-After": "0"}), httpx.Response(200), httpx.Response(200)]
        )
        async with make_client(rate=rc) as client:
            await get_response(client, HOST, URL)  # 429 -> interval 0.5, immediate retry has to wait for it
            await get_response(client, HOST, URL)
    assert t.sleeps[0] == 0.0  # Retry-After: 0
    assert t.sleeps[1] == 0.5  # paced at the slowed interval
    assert 0.4 < t.sleeps[2] < 0.5  # decayed a little after the success


async def test_retries_of_one_request_do_not_compound_the_slowdown():
    t = FakeTime()
    rc = rate(t)
    with respx.mock() as mock:
        route = mock.get(URL).mock(side_effect=[httpx.Response(429, headers={"Retry-After": "0"})] * 4)
        async with make_client(rate=rc) as client:
            resp = await get_response(client, HOST, URL)  # first try + 3 retries, all 429
            assert resp.status_code == 429 and route.call_count == 4
            assert rc.interval(HOST) == 2 * http.MIN_INTERVAL  # slowed once, not 2**4 times
            route.side_effect = [httpx.Response(429, headers={"Retry-After": "0"}), httpx.Response(200)]
            await get_response(client, HOST, URL)  # a new request's 429 slows down again, its success decays
    assert rc.interval(HOST) == pytest.approx(4 * http.MIN_INTERVAL * http.DECAY)


async def test_clients_without_explicit_rate_control_get_their_own():
    async with make_client() as a, make_client() as b:
        assert http.rate_control(a) is http.rate_control(a)
        assert http.rate_control(a) is not http.rate_control(b)


# ─── Streaming ──────────────────────────────────────────────────────────


class TrackedBody:
    """Async response body that records whether it was read to the end and whether it was closed."""

    def __init__(self, data: bytes = b"err"):
        self.data, self.read, self.closed = data, False, False

    async def __aiter__(self):
        yield self.data
        self.read = True

    async def aclose(self):
        self.closed = True


async def test_stream_response_yields_an_unread_200_and_closes_it_afterwards():
    t = FakeTime()
    with respx.mock() as mock:
        mock.get(URL).respond(200, content=b'{"a": 1}')
        async with make_client(rate=rate(t)) as client:
            async with stream_response(client, HOST, URL) as resp:
                assert resp.status_code == 200
                assert not resp.is_stream_consumed  # the body is left to the caller
                body = b"".join([c async for c in resp.aiter_bytes()])
            assert body == b'{"a": 1}' and resp.is_closed


async def test_stream_response_holds_the_host_slot_while_the_body_is_streamed():
    with respx.mock() as mock:
        mock.get(URL).respond(200, content=b"x")
        async with make_client(rate=rate(FakeTime())) as client:
            async with stream_response(client, HOST, URL):
                sem = host_limiter(HOST)
                for _ in range(http.DEFAULT_PER_HOST - 1):
                    await sem.acquire()
                assert sem.locked()  # one slot is still ours
                for _ in range(http.DEFAULT_PER_HOST - 1):
                    sem.release()
            assert not host_limiter(HOST).locked()


async def test_stream_response_retries_429_after_retry_after_and_drains_the_error_body():
    t = FakeTime()
    err = TrackedBody()
    with respx.mock() as mock:
        route = mock.get(URL).mock(
            side_effect=[
                httpx.Response(429, headers={"Retry-After": "3"}, content=err),
                httpx.Response(200, content=b"ok"),
            ]
        )
        async with make_client(rate=rate(t)) as client:
            async with stream_response(client, HOST, URL) as resp:
                assert resp.status_code == 200 and await resp.aread() == b"ok"
    assert route.call_count == 2 and t.sleeps == [3.0]
    assert err.read  # the error body was consumed (and so released) before the retry


async def test_stream_response_returns_the_last_error_after_the_retries_with_backoff():
    t = FakeTime()
    with respx.mock() as mock:
        route = mock.get(URL).mock(side_effect=[httpx.Response(503)] * 4)
        async with make_client(rate=rate(t)) as client:
            async with stream_response(client, HOST, URL) as resp:
                assert resp.status_code == 503
    assert route.call_count == 4 and t.sleeps == [2.0, 4.0, 8.0]


@pytest.mark.parametrize("status", [404, 410, 500])
async def test_stream_response_does_not_retry_other_statuses(status):
    t = FakeTime()
    with respx.mock() as mock:
        route = mock.get(URL).respond(status)
        async with make_client(rate=rate(t)) as client:
            async with stream_response(client, HOST, URL) as resp:
                assert resp.status_code == status
    assert route.call_count == 1 and t.sleeps == []


async def test_stream_response_paces_and_slows_down_like_get():
    t = FakeTime()
    rc = rate(t)
    with respx.mock() as mock:
        route = mock.get(URL).mock(side_effect=[httpx.Response(429, headers={"Retry-After": "0"})] * 4)
        async with make_client(rate=rc) as client:
            async with stream_response(client, HOST, URL) as resp:
                assert resp.status_code == 429
            assert route.call_count == 4
            assert rc.interval(HOST) == 2 * http.MIN_INTERVAL  # slowed once, retries do not compound it
            route.side_effect = None
            route.respond(200)
            t.now += 10
            async with stream_response(client, HOST, URL):
                pass
            async with stream_response(client, HOST, URL):
                pass
    assert t.sleeps[-1] == pytest.approx(2 * http.MIN_INTERVAL * http.DECAY)  # paced at the decayed interval


async def test_stream_response_transport_errors_raise():
    with respx.mock() as mock:
        mock.get(URL).mock(side_effect=httpx.ConnectError("boom"))
        async with make_client(rate=rate(FakeTime())) as client:
            with pytest.raises(httpx.ConnectError):
                async with stream_response(client, HOST, URL):
                    pass
