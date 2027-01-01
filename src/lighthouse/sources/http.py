"""Outbound HTTP for the sources: one client per run, per-host pacing and limits, and 429/503 retries.

Every GET goes through `get_response` (body read in full) or `stream_response` (body left to the caller), which
- waits for its turn on the host (`RateControl`: a minimum interval between request starts to the same host,
  doubled when a request's first attempt gets HTTP 429 (its retries do not compound it) up to MAX_INTERVAL
  and decayed slowly back after successful responses),
- holds one of the host's DEFAULT_PER_HOST concurrent slots while the request runs,
- on HTTP 429 or 503 waits `Retry-After` (seconds or HTTP date, capped) or an exponential backoff with jitter,
  and retries up to MAX_RETRIES times before returning the error response.

`stream_response` keeps the host slot until the caller has finished streaming the body (as `get_response` does
while it reads it), so big board responses are parsed in chunks instead of being held whole in memory.

Pacing state lives on the run's client, so a host slowed down by 429s stays slow for the rest of the run.
Sleep, clock and jitter are injectable (`make_client(rate=RateControl(...))`) so tests never wait.
"""

import asyncio
import logging
import math
import random
import time
import weakref
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime

import httpx

log = logging.getLogger(__name__)

TIMEOUT_SECONDS = 20
USER_AGENT = "Lighthouse/1.0"
DEFAULT_PER_HOST = 8

RETRY_STATUSES = frozenset({429, 503})
MAX_RETRIES = 3
BACKOFF_BASE = 2.0  # seconds before the first retry without Retry-After; doubles per retry (2, 4, 8)
BACKOFF_JITTER = 0.25  # up to +25% random extra, so parallel retries do not line up
RETRY_AFTER_DEFAULT = 5.0
RETRY_AFTER_MAX = 30.0

MIN_INTERVAL = 0.25  # seconds between request starts to one host
HOST_MIN_INTERVALS = {"boards-api.greenhouse.io": 0.5}  # hosts known to rate-limit hard get a slower start
MAX_INTERVAL = 5.0
SLOWDOWN = 2.0  # interval factor on each 429
DECAY = 0.9  # interval factor on each successful response, down to the host's minimum

Sleep = Callable[[float], Awaitable[None]]

default_sleep: Sleep = asyncio.sleep  # used by RateControls created without a sleep (tests replace it)

_limiters: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, dict[str, asyncio.Semaphore]]" = (
    weakref.WeakKeyDictionary()
)


def retry_after_seconds(value: str | None) -> float:
    """Seconds to wait from a Retry-After header (delta-seconds or HTTP date), clamped to [0, RETRY_AFTER_MAX];
    RETRY_AFTER_DEFAULT when missing, unparseable or NaN."""
    if not value or not value.strip():
        return RETRY_AFTER_DEFAULT
    try:
        seconds = float(value.strip())
    except ValueError:
        try:
            seconds = (parsedate_to_datetime(value) - datetime.now(UTC)).total_seconds()
        except (TypeError, ValueError):
            return RETRY_AFTER_DEFAULT
    if math.isnan(seconds):
        return RETRY_AFTER_DEFAULT
    return min(max(seconds, 0.0), RETRY_AFTER_MAX)


@dataclass
class _HostPace:
    interval: float
    minimum: float
    last_start: float = -math.inf


class RateControl:
    """Per-host pacing and the 429/503 retry policy for one client (one run)."""

    def __init__(
        self,
        *,
        sleep: Sleep | None = None,
        clock: Callable[[], float] = time.monotonic,
        jitter: Callable[[], float] = random.random,
        min_interval: float = MIN_INTERVAL,
        host_intervals: dict[str, float] | None = None,
        max_interval: float = MAX_INTERVAL,
        retries: int = MAX_RETRIES,
    ):
        self.sleep = sleep if sleep is not None else default_sleep
        self.clock, self.jitter = clock, jitter
        self.min_interval, self.max_interval, self.retries = min_interval, max_interval, retries
        self.host_intervals = HOST_MIN_INTERVALS if host_intervals is None else host_intervals
        self._hosts: dict[str, _HostPace] = {}

    def _pace(self, host: str) -> _HostPace:
        if host not in self._hosts:
            minimum = self.host_intervals.get(host, self.min_interval)
            self._hosts[host] = _HostPace(minimum, minimum)
        return self._hosts[host]

    def interval(self, host: str) -> float:
        """Current minimum spacing between request starts to `host`."""
        return self._pace(host).interval

    async def wait_turn(self, host: str) -> None:
        """Reserve the host's next start slot (no await between reading and claiming it) and sleep until then."""
        pace = self._pace(host)
        now = self.clock()
        start = max(now, pace.last_start + pace.interval)
        pace.last_start = start
        if start > now:
            await self.sleep(start - now)

    def observe(self, host: str, status: int, *, retry: bool = False) -> None:
        """Slow the host down on a 429 to a request's first attempt (a retry's 429 reports the same overload, so
        it does not slow down again); let it speed up again slowly on anything that is not a retry status."""
        pace = self._pace(host)
        if status == 429:
            if not retry:
                pace.interval = min(self.max_interval, pace.interval * SLOWDOWN)
        elif status not in RETRY_STATUSES:
            pace.interval = max(pace.minimum, pace.interval * DECAY)

    def retry_wait(self, resp: httpx.Response, attempt: int) -> float:
        header = resp.headers.get("Retry-After")
        if header is not None:
            return retry_after_seconds(header)
        backoff = BACKOFF_BASE * 2**attempt * (1 + BACKOFF_JITTER * self.jitter())
        return min(backoff, RETRY_AFTER_MAX)

    async def get(
        self, client: httpx.AsyncClient, host: str, url: str, headers: dict[str, str] | None = None
    ) -> httpx.Response:
        attempt = 0
        while True:
            await self.wait_turn(host)
            async with host_limiter(host):
                resp = await client.get(url, headers=headers)
            self.observe(host, resp.status_code, retry=attempt > 0)
            if resp.status_code not in RETRY_STATUSES or attempt >= self.retries:
                return resp
            wait = self.retry_wait(resp, attempt)
            attempt += 1
            log.debug(
                "%s: HTTP %d, retry %d/%d in %.1fs (interval now %.2fs)",
                host,
                resp.status_code,
                attempt,
                self.retries,
                wait,
                self.interval(host),
            )
            await self.sleep(wait)

    @asynccontextmanager
    async def stream(
        self, client: httpx.AsyncClient, host: str, url: str, headers: dict[str, str] | None = None
    ) -> AsyncIterator[httpx.Response]:
        """`get` with the body left unread: yields the open response, holding the host slot until the caller
        leaves the block (the response is closed then). Retried 429/503 bodies are read and closed first."""
        attempt = 0
        while True:
            await self.wait_turn(host)
            async with host_limiter(host), client.stream("GET", url, headers=headers) as resp:
                self.observe(host, resp.status_code, retry=attempt > 0)
                if resp.status_code not in RETRY_STATUSES or attempt >= self.retries:
                    yield resp
                    return
                await resp.aread()  # small error body; drained so the connection can be reused
                wait = self.retry_wait(resp, attempt)
            attempt += 1
            log.debug(
                "%s: HTTP %d, retry %d/%d in %.1fs (interval now %.2fs)",
                host,
                resp.status_code,
                attempt,
                self.retries,
                wait,
                self.interval(host),
            )
            await self.sleep(wait)


_rates: "weakref.WeakKeyDictionary[httpx.AsyncClient, RateControl]" = weakref.WeakKeyDictionary()


def make_client(rate: RateControl | None = None) -> httpx.AsyncClient:
    client = httpx.AsyncClient(timeout=TIMEOUT_SECONDS, headers={"User-Agent": USER_AGENT}, follow_redirects=True)
    if rate is not None:
        _rates[client] = rate
    return client


def rate_control(client: httpx.AsyncClient) -> RateControl:
    """The client's RateControl (created on first use when `make_client` was not given one)."""
    if client not in _rates:
        _rates[client] = RateControl()
    return _rates[client]


def host_limiter(host: str) -> asyncio.Semaphore:
    """Shared semaphore bounding concurrent requests to `host` (per event loop)."""
    per_loop = _limiters.setdefault(asyncio.get_running_loop(), {})
    if host not in per_loop:
        per_loop[host] = asyncio.Semaphore(DEFAULT_PER_HOST)
    return per_loop[host]


async def get_response(
    client: httpx.AsyncClient, host: str, url: str, headers: dict[str, str] | None = None
) -> httpx.Response:
    """Paced GET under the per-host limit, retrying 429/503 (the body is read before the slot is released).

    Returns the last response (possibly still 429/503 after the retries). Raises httpx.HTTPError on transport
    failure.
    """
    return await rate_control(client).get(client, host, url, headers)


def stream_response(
    client: httpx.AsyncClient, host: str, url: str, headers: dict[str, str] | None = None
) -> AbstractAsyncContextManager[httpx.Response]:
    """Paced streaming GET under the per-host limit, retrying 429/503 like `get_response`.

    `async with stream_response(...) as resp:` gives the last response (possibly still 429/503) with its body
    unread; the host slot is held and the response stays open until the block ends. Raises httpx.HTTPError on
    transport failure (also while the body is streamed).
    """
    return rate_control(client).stream(client, host, url, headers)


def json_body(resp: httpx.Response) -> tuple[int, object | None]:
    """(status, parsed body); body is None unless 200. Invalid JSON raises ValueError."""
    if resp.status_code != 200:
        return resp.status_code, None
    return 200, resp.json()


async def get_json(
    client: httpx.AsyncClient, host: str, url: str, headers: dict[str, str] | None = None
) -> tuple[int, object | None]:
    """`get_response`, then (status, parsed body); body is None unless 200 with valid JSON.

    Raises httpx.HTTPError on transport failure; invalid JSON raises ValueError.
    """
    return json_body(await get_response(client, host, url, headers))
