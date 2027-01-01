"""Source framework: shared job/batch types, HTML cleanup and lookback filtering."""

import asyncio
import gc
import hashlib
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Protocol

import httpx
import ijson
from selectolax.lexbor import LexborHTMLParser as HTMLParser

log = logging.getLogger(__name__)

try:
    _ijson = ijson.get_backend("yajl2_c")  # C parser: an order of magnitude faster than the pure-Python one
except ImportError:  # wheel without the C extension
    _ijson = ijson

STREAM_CHUNK = 64 * 1024  # decoded bytes parsed per step; bounds the raw body held at once
_BOM = b"\xef\xbb\xbf"  # UTF-8 byte order mark
GC_AFTER_BYTES = 5 * 1024 * 1024  # a board body above this triggers gc.collect() once its batch is built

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
    description: str | None  # None: deferred, fetched later with the source's `describe` (see `Source`)
    posted_at: datetime | None
    remote_flag: bool | None
    tags: tuple[str, ...] = ()
    ats_board_id: int | None = None
    listing_hash: str | None = None  # deferred jobs: fingerprint of the listing fields (`listing_fingerprint`)


@dataclass
class FetchBatch:
    source: str
    jobs: list[RawJob] = field(default_factory=list)
    board_id: int | None = None
    complete: bool = False
    error: str | None = None
    status: int | None = None
    detected_host: str | None = None
    body_bytes: int = 0  # decoded response bytes streamed for this batch (drives the GC after big boards)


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
    """A job source. `fetch` streams its batches.

    Optional capability (not part of this protocol; detected with `describer`): a source may return jobs with
    `description=None` ("deferred", carrying a `listing_hash`) when its listing omits the descriptions, and then
    implements

        async def describe(self, ctx: FetchContext, job: RawJob) -> str | None

    returning the job's plain-text description, or None when it cannot be fetched (it never raises). The pipeline
    calls it only for deferred jobs some approved user wants and whose listing is new or changed (Greenhouse).
    """

    name: str

    def fetch(self, ctx: FetchContext) -> AsyncIterator[FetchBatch]: ...


Describe = Callable[[FetchContext, RawJob], Awaitable[str | None]]


def describer(source: object) -> Describe | None:
    """The source's optional `describe(ctx, job)`, or None when it has none."""
    describe = getattr(source, "describe", None)
    return describe if callable(describe) else None


def listing_fingerprint(*fields: object) -> str:
    """Stable hash of a deferred job's listing fields (None and "" hash alike)."""
    return hashlib.sha256("\x1f".join("" if f is None else str(f) for f in fields).encode()).hexdigest()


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


class _BoardJobs:
    """Collects one board's parsed items: unparseable items (None or raising) are counted, duplicates keep the
    first occurrence."""

    def __init__(self, source: str, board: BoardRef, parse: Callable[[object], RawJob | None]):
        self.source, self.board, self.parse = source, board, parse
        self.jobs: dict[str, RawJob] = {}
        self.skipped = 0

    def add(self, item: object) -> None:
        try:
            job = self.parse(item)
        except Exception as exc:
            log.debug("%s board %s: skipping unparseable item: %r", self.source, self.board.slug, exc)
            job = None
        if job is None:
            self.skipped += 1
        else:
            self.jobs.setdefault(job.source_job_id, job)

    def batch(
        self, status: int, detected_host: str | None, error: str | None = None, body_bytes: int = 0
    ) -> FetchBatch:
        if self.skipped:
            log.info(
                "%s board %s: %d unparseable item(s); not closing missing jobs this run",
                self.source,
                self.board.slug,
                self.skipped,
            )
        return FetchBatch(
            self.source,
            list(self.jobs.values()),
            board_id=self.board.id,
            complete=not (self.skipped or error),
            error=error,
            status=status,
            detected_host=detected_host,
            body_bytes=body_bytes,
        )


def board_batch(
    source: str,
    board: BoardRef,
    status: int,
    body: object | None,
    extract: Callable[[object], list | None],
    parse: Callable[[object], RawJob | None],
    detected_host: str | None = None,
) -> FetchBatch:
    """Turn one already-parsed board response into a FetchBatch (the in-memory counterpart of `stream_board`).

    Non-200 / unparseable bodies give an incomplete batch. Items that fail to parse (or raise) are skipped
    individually and make the batch incomplete, so closure never runs on a partial parse; duplicate ids keep the
    first occurrence.
    """
    if body is None:
        return FetchBatch(source, board_id=board.id, status=status, error=f"HTTP {status}")
    items = extract(body)
    if items is None:
        return FetchBatch(source, board_id=board.id, status=status, error="unexpected response shape")
    jobs = _BoardJobs(source, board, parse)
    for item in items:
        jobs.add(item)
    return jobs.batch(status, detected_host)


async def stream_board(
    source: str,
    board: BoardRef,
    resp: httpx.Response,
    items_prefix: str,
    parse: Callable[[object], RawJob | None],
    detected_host: str | None = None,
) -> FetchBatch:
    """`board_batch` for an open streaming response, parsed incrementally: the body is read in STREAM_CHUNK pieces
    and fed to ijson, and each item of the job array at `items_prefix` (an ijson prefix: "jobs.item" for
    `{"jobs": [...]}`, "item" for a top-level array) is built, parsed and dropped before the next one, so neither
    the raw body nor the parsed document is ever held whole.

    Non-200 → incomplete batch "HTTP N" (body not read). Malformed JSON or no array at the prefix → incomplete
    batch with an error (jobs parsed before a syntax error are kept). Per-item failures as in `board_batch`.
    Numbers come out as int/float (never Decimal). Transport errors while streaming raise httpx.HTTPError.

    Parsing (including html_to_text) runs on the event loop and yields to it after every chunk, so the loop never
    stalls for longer than one chunk's worth of items.
    """
    if resp.status_code != 200:
        return FetchBatch(source, board_id=board.id, status=resp.status_code, error=f"HTTP {resp.status_code}")
    parent, _, last = items_prefix.rpartition(".")
    if last != "item":
        raise ValueError(f"items_prefix must end with 'item': {items_prefix!r}")
    jobs = _BoardJobs(source, board, parse)
    events = ijson.sendable_list()
    parser = _ijson.parse_coro(events, use_float=True)
    found = False  # saw the array at `parent`
    builder: ijson.ObjectBuilder | None = None
    depth = 0
    body_bytes = 0
    error: str | None = None

    def consume() -> None:
        nonlocal found, builder, depth
        for prefix, event, value in events:
            if builder is not None:  # inside an item
                if event in ("start_map", "start_array"):
                    depth += 1
                elif event in ("end_map", "end_array"):
                    depth -= 1
                    if not depth:
                        builder.event(event, value)
                        item, builder = builder.value, None
                        jobs.add(item)
                        continue
                builder.event(event, value)
            elif prefix == items_prefix:
                if event in ("start_map", "start_array"):
                    builder, depth = ijson.ObjectBuilder(), 1
                    builder.event(event, value)
                else:  # a scalar where a job object belongs
                    jobs.add(value)
            elif prefix == parent and event == "start_array":
                found = True
        del events[:]

    head: bytes | None = (
        b""  # the first bytes, held until a UTF-8 byte order mark can be ruled out (json.loads skips one)
    )
    try:
        async for chunk in resp.aiter_bytes(STREAM_CHUNK):
            body_bytes += len(chunk)
            if head is not None:
                head += chunk
                if len(head) < len(_BOM):
                    continue
                chunk, head = head.removeprefix(_BOM), None
            parser.send(chunk)
            consume()
            await asyncio.sleep(0)
        if head:  # a body shorter than a byte order mark
            parser.send(head.removeprefix(_BOM))
        parser.close()  # end of document: raises on truncated JSON
        consume()
    except ijson.JSONError as exc:
        consume()  # items completed before the error in the same chunk
        log.info("%s board %s: invalid JSON: %s", source, board.slug, exc)
        error = f"invalid JSON: {exc}"
    finally:
        del events[:]
        builder = None
    if error is None and not found:
        return FetchBatch(
            source, board_id=board.id, status=200, error="unexpected response shape", body_bytes=body_bytes
        )
    return jobs.batch(200, detected_host, error, body_bytes)


async def fetch_boards(
    ctx: FetchContext, ats: str, fetch_one: Callable[[FetchContext, BoardRef], Awaitable[FetchBatch]]
) -> AsyncIterator[FetchBatch]:
    """Fetch this ATS's boards, yielding each batch as soon as it is ready.

    With `ctx.board_concurrency` 1 (the default) boards are fetched strictly one at a time: the next board is only
    requested after the consumer has handled the previous batch, so at most one board's response is in memory.
    Larger values use that many workers feeding a queue of the same size; workers stall while it is full, so
    memory stays bounded by the pool size, not the number of boards.

    After a board whose body exceeded GC_AFTER_BYTES, `gc.collect()` runs before its batch is handed on.

    A failing board never raises: it yields an incomplete batch carrying the error. Any other error (e.g. from the
    board list itself) ends the stream and is raised, in the pool after the boards already handed out arrive.
    """
    boards = (b for b in ctx.boards if b.ats == ats)

    async def guarded(board: BoardRef) -> FetchBatch:
        try:
            batch = await fetch_one(ctx, board)
        except Exception as exc:  # a broken board must never abort the others
            log.warning("%s board %s failed: %r", ats, board.slug, exc)
            return FetchBatch(source=ats, board_id=board.id, error=f"{type(exc).__name__}: {exc}")
        if batch.body_bytes > GC_AFTER_BYTES:
            # The board's response and parse state are unreachable now, but httpx responses sit in reference
            # cycles that only the cyclic GC frees; collect before the next big board piles on top.
            gc.collect()
        return batch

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
