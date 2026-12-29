"""Source framework: shared job/batch types, HTML cleanup and lookback filtering."""

import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Protocol

import httpx
from selectolax.lexbor import LexborHTMLParser as HTMLParser

from lighthouse.sources.http import json_body

log = logging.getLogger(__name__)

# Arbeitnow's visa-sponsorship feed tags its jobs with this; gate and eligibility treat it as sponsorship.
ARBEITNOW_VISA_TAG = "arbeitnow_visa"

_BLOCK_TAGS = ("p", "div", "br", "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "tr", "blockquote", "section", "pre")


@dataclass(frozen=True)
class RawJob:
    source: str
    source_job_id: str
    url: str
    title: str
    company: str | None
    location: str | None
    description: str
    posted_at: datetime | None
    remote_flag: bool | None
    tags: tuple[str, ...] = ()
    ats_board_id: int | None = None


@dataclass
class FetchBatch:
    source: str
    jobs: list[RawJob] = field(default_factory=list)
    board_id: int | None = None
    complete: bool = False
    error: str | None = None
    status: int | None = None
    detected_host: str | None = None


@dataclass(frozen=True)
class BoardRef:
    id: int
    ats: str
    slug: str
    host: str = "global"


@dataclass
class FetchContext:
    http: httpx.AsyncClient
    boards: list[BoardRef]
    titles: list[str]
    countries: frozenset[str]
    lookback: timedelta
    now: datetime
    himalayas_key: str = ""
    residence_countries: frozenset[str] = frozenset()  # approved users' residences (remote search filters)
    board_concurrency: int = 1  # ATS boards fetched at once (FETCH_CONCURRENCY)


class Source(Protocol):
    name: str

    def fetch(self, ctx: FetchContext) -> AsyncIterator[FetchBatch]: ...


def html_to_text(html: str) -> str:
    """Plain text from HTML, keeping paragraph and list-item breaks."""
    if not html or not html.strip():
        return ""
    tree = HTMLParser(html)
    for tag in ("script", "style"):
        for node in tree.css(tag):
            node.decompose()
    for node in tree.css("li"):
        node.insert_before("\n- ")
    for node in tree.css(",".join(_BLOCK_TAGS)):
        node.insert_after("\n")
    text = tree.body.text(strip=False) if tree.body is not None else tree.text(strip=False)
    text = text.replace("\xa0", " ")
    return "\n".join(line for line in (" ".join(raw.split()) for raw in text.splitlines()) if line)


def within_lookback(job: RawJob, now: datetime, lookback: timedelta) -> bool:
    """Keep jobs with unknown posting date (recall over precision) or posted within the lookback window."""
    return job.posted_at is None or job.posted_at >= now - lookback


def clean_posted_at(value: datetime | None, now: datetime) -> datetime | None:
    """Normalise to UTC; dates more than a day in the future are treated as unknown."""
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    value = value.astimezone(UTC)
    return None if value > now + timedelta(days=1) else value


def parse_iso(raw: object, now: datetime) -> datetime | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        return clean_posted_at(datetime.fromisoformat(raw.strip()), now)
    except ValueError:
        return None


def epoch_seconds(raw: object, now: datetime) -> datetime | None:
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None
    try:
        return clean_posted_at(datetime.fromtimestamp(raw, tz=UTC), now)
    except (OverflowError, OSError, ValueError):
        return None


def slug_company(slug: str) -> str:
    return slug.replace("-", " ").replace("_", " ").title()


def str_or_none(value: object) -> str | None:
    if isinstance(value, (str, int)) and not isinstance(value, bool):
        text = str(value).strip()
        return text or None
    return None


def board_batch(
    source: str,
    board: BoardRef,
    status: int,
    body: object | None,
    extract: Callable[[object], list | None],
    parse: Callable[[object], RawJob | None],
    detected_host: str | None = None,
) -> FetchBatch:
    """Turn one board response into a FetchBatch.

    Non-200 / unparseable bodies give an incomplete batch. Items that fail to parse (or raise) are skipped
    individually and make the batch incomplete, so closure never runs on a partial parse; duplicate ids keep the
    first occurrence.
    """
    if body is None:
        return FetchBatch(source, board_id=board.id, status=status, error=f"HTTP {status}")
    items = extract(body)
    if items is None:
        return FetchBatch(source, board_id=board.id, status=status, error="unexpected response shape")
    jobs: dict[str, RawJob] = {}
    skipped = 0
    for item in items:
        try:
            job = parse(item)
        except Exception as exc:
            log.debug("%s board %s: skipping unparseable item: %r", source, board.slug, exc)
            job = None
        if job is None:
            skipped += 1
        else:
            jobs.setdefault(job.source_job_id, job)
    if skipped:
        log.info("%s board %s: %d unparseable item(s); not closing missing jobs this run", source, board.slug, skipped)
    return FetchBatch(
        source, list(jobs.values()), board_id=board.id, complete=not skipped, status=status,
        detected_host=detected_host,
    )


async def parse_board(
    source: str,
    board: BoardRef,
    resp: httpx.Response,
    extract: Callable[[object], list | None],
    parse: Callable[[object], RawJob | None],
    detected_host: str | None = None,
) -> FetchBatch:
    """`board_batch` for a board's JSON response, run in a worker thread: decoding and HTML-to-text are
    CPU-bound and would otherwise stall the event loop. Invalid JSON raises ValueError."""

    def work() -> FetchBatch:
        status, body = json_body(resp)
        return board_batch(source, board, status, body, extract, parse, detected_host)

    return await asyncio.to_thread(work)


async def fetch_boards(
    ctx: FetchContext, ats: str, fetch_one: Callable[[FetchContext, BoardRef], Awaitable[FetchBatch]]
) -> AsyncIterator[FetchBatch]:
    """Fetch this ATS's boards, yielding each batch as soon as it is ready.

    With `ctx.board_concurrency` 1 (the default) boards are fetched strictly one at a time: the next board is only
    requested after the consumer has handled the previous batch, so at most one board's response is in memory.
    Larger values use that many workers feeding a queue of the same size; workers stall while it is full, so
    memory stays bounded by the pool size, not the number of boards.

    A failing board never raises: it yields an incomplete batch carrying the error. Any other error (e.g. from the
    board list itself) ends the stream and is raised, in the pool after the boards already handed out arrive.
    """
    boards = (b for b in ctx.boards if b.ats == ats)

    async def guarded(board: BoardRef) -> FetchBatch:
        try:
            return await fetch_one(ctx, board)
        except Exception as exc:  # a broken board must never abort the others
            log.warning("%s board %s failed: %r", ats, board.slug, exc)
            return FetchBatch(source=ats, board_id=board.id, error=f"{type(exc).__name__}: {exc}")

    workers = max(1, ctx.board_concurrency)
    if workers == 1:
        for board in boards:
            yield await guarded(board)
        return

    queue: asyncio.Queue[FetchBatch | None] = asyncio.Queue(maxsize=workers)
    errors: list[Exception] = []

    async def worker() -> None:
        try:
            for board in boards:  # shared generator: each worker takes the next board
                await queue.put(await guarded(board))
        except Exception as exc:  # not a board fetch (`guarded` catches those): e.g. the board list itself broke
            log.warning("%s board worker failed: %r", ats, exc)
            errors.append(exc)
        finally:
            # This worker is done, whatever happened, so the consumer never waits forever. Skipped when the
            # consumer cancelled us: it no longer reads the queue, and a put on a full queue would never return.
            if not asyncio.current_task().cancelling():
                await queue.put(None)

    tasks = [asyncio.create_task(worker()) for _ in range(workers)]
    try:
        running = workers
        while running:
            batch = await queue.get()
            if batch is None:
                running -= 1
            else:
                yield batch
        if errors:  # boards already handed out were delivered above; now surface it like the sequential path
            raise errors[0]
    finally:
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
