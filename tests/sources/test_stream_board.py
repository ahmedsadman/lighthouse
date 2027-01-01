"""`stream_board`: incremental board parsing with the same semantics as `board_batch`, and the GC after big boards."""

import asyncio
import copy
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import httpx
import pytest

from lighthouse.sources import base
from lighthouse.sources.ashby import AshbySource
from lighthouse.sources.base import (
    BoardRef,
    FetchBatch,
    FetchContext,
    board_batch,
    fetch_boards,
    stream_board,
)
from lighthouse.sources.greenhouse import GreenhouseSource
from lighthouse.sources.lever import LeverSource

FIXTURES = Path(__file__).parent.parent / "fixtures"
NOW = datetime(2026, 12, 28, 9, 0, tzinfo=UTC)
BOARD = BoardRef(7, "x", "stripe")
CTX = FetchContext(None, [BOARD], [], frozenset(), timedelta(days=30), NOW)


def load(name):
    return json.loads((FIXTURES / name).read_text())


def response(body: bytes | str | object, status: int = 200, chunk: int = 7) -> httpx.Response:
    """A streaming response delivering `body` in small chunks (splitting tokens across chunk boundaries)."""
    data = body.encode() if isinstance(body, str) else body if isinstance(body, bytes) else json.dumps(body).encode()

    async def chunks():
        for i in range(0, len(data), chunk):
            yield data[i : i + chunk]

    return httpx.Response(status, content=chunks())


ADAPTERS = {
    "greenhouse": (GreenhouseSource(), "greenhouse_board.json", "jobs.item", lambda b: b["jobs"]),
    "ashby": (AshbySource(), "ashby_board.json", "jobs.item", lambda b: b["jobs"]),
    "lever": (LeverSource(), "lever_board.json", "item", lambda b: b),
}


def parser(src):
    return lambda item: src._parse(item, BOARD, CTX)


async def stream(ats, body, **kw) -> FetchBatch:
    src, _, prefix, _ = ADAPTERS[ats]
    return await stream_board(src.name, BOARD, response(body, **kw), prefix, parser(src))


@pytest.mark.parametrize("ats", ADAPTERS)
@pytest.mark.parametrize("clean", [False, True])
async def test_stream_board_matches_board_batch_on_the_fixtures(ats, clean):
    src, fixture, _, items = ADAPTERS[ats]
    body = load(fixture)
    if clean:  # without the deliberately malformed item, so the complete flag is compared both ways
        lst = items(body)
        lst[:] = [j for j in lst if parser(src)(j) is not None]
    expected = board_batch(src.name, BOARD, 200, body, lambda b: items(b), parser(src))
    got = await stream(ats, body)
    assert got.jobs == expected.jobs and len(got.jobs) == 3
    assert (got.complete, got.status, got.error, got.board_id) == (expected.complete, 200, None, 7)
    assert got.complete is clean


async def test_duplicate_ids_keep_the_first():
    body = load("lever_board.json")
    dup = copy.deepcopy(body[0])
    dup["text"] = "Second copy"
    body.append(dup)
    batch = await stream("lever", body)
    assert [j.source_job_id for j in batch.jobs].count(dup["id"]) == 1
    assert "Second copy" not in [j.title for j in batch.jobs]


@pytest.mark.parametrize("status", [404, 429, 500])
async def test_non_200_is_an_incomplete_batch_with_the_status(status):
    batch = await stream("greenhouse", b"<html>error</html>", status=status)
    assert (batch.complete, batch.status, batch.error, batch.jobs, batch.board_id) == (
        False,
        status,
        f"HTTP {status}",
        [],
        7,
    )


@pytest.mark.parametrize("body", [b"<html>nope", b"", b'{"jobs": [', b'{"jobs": []} trailing'])
async def test_malformed_json_is_incomplete_with_an_error(body):
    batch = await stream("greenhouse", body)
    assert batch.complete is False and batch.status == 200 and batch.error and batch.jobs == []


async def test_truncated_document_keeps_earlier_jobs_but_is_incomplete():
    data = json.dumps(load("greenhouse_board.json")).encode()
    cut = data.index(b'"id": 8138044')  # inside the second job
    batch = await stream("greenhouse", data[:cut])
    assert batch.complete is False and batch.error
    assert len(batch.jobs) >= 1


@pytest.mark.parametrize(
    ("ats", "body"),
    [
        ("greenhouse", {"unexpected": 1}),
        ("greenhouse", {"jobs": {"id": 1}}),
        ("greenhouse", {"jobs": "none"}),
        ("greenhouse", [{"jobs": []}]),
        ("lever", {"x": 1}),
        ("lever", '"text"'),  # a JSON string, not an array
    ],
)
async def test_missing_job_array_is_incomplete(ats, body):
    batch = await stream(ats, body)
    assert (batch.complete, batch.error, batch.jobs) == (False, "unexpected response shape", [])


@pytest.mark.parametrize(("ats", "body"), [("greenhouse", {"jobs": [], "meta": {"total": 0}}), ("lever", [])])
async def test_empty_job_array_is_a_complete_empty_batch(ats, body):
    batch = await stream(ats, body)
    assert (batch.complete, batch.error, batch.jobs) == (True, None, [])


async def test_bad_items_are_skipped_and_make_the_batch_incomplete():
    body = load("lever_board.json")
    body[1]["lists"] = 5  # makes the parser raise
    body.insert(0, "not an object")
    body.insert(0, [1, 2])
    batch = await stream("lever", body)
    assert batch.complete is False and batch.error is None
    assert body[2]["id"] in {j.source_job_id for j in batch.jobs}


async def test_numbers_are_floats_not_decimals():
    seen: list[object] = []

    def parse(item):
        seen.append(item["n"])

    await stream_board("lever", BOARD, response([{"n": 1.5}, {"n": 2}]), "item", parse)
    assert seen == [1.5, 2] and not any(isinstance(v, Decimal) for v in seen)
    assert isinstance(seen[0], float) and isinstance(seen[1], int)


async def test_lever_fractional_epoch_and_greenhouse_int_id_parse():
    lever = [j for j in load("lever_board.json") if j.get("text")]
    lever[0]["createdAt"] = 1786469891368.5
    batch = await stream("lever", lever)
    assert batch.jobs[0].posted_at == datetime.fromtimestamp(1786469891.3685, tz=UTC)
    gh = load("greenhouse_board.json")
    assert isinstance(gh["jobs"][0]["id"], int)
    batch = await stream("greenhouse", gh)
    assert batch.jobs[0].source_job_id == str(gh["jobs"][0]["id"])


async def test_body_bytes_counts_the_streamed_body():
    data = json.dumps(load("ashby_board.json")).encode()
    batch = await stream("ashby", data, chunk=1000)
    assert batch.body_bytes == len(data)


async def test_parsing_yields_to_the_event_loop():
    body = [{"id": str(i), "text": "t", "hostedUrl": "u", "pad": "x" * 2000} for i in range(400)]
    ticks = 0
    done = False

    async def ticker():
        nonlocal ticks
        while not done:
            ticks += 1
            await asyncio.sleep(0)

    task = asyncio.create_task(ticker())
    src = LeverSource()
    # Everything is buffered (no network waits), so only explicit yields let the ticker run.
    resp = httpx.Response(200, content=json.dumps(body).encode())
    batch = await stream_board("lever", BOARD, resp, "item", parser(src))
    done = True
    await task
    assert len(batch.jobs) == 400
    assert ticks >= 5


# ─── GC after big boards ────────────────────────────────────────────────


@pytest.mark.parametrize(("body_bytes", "collects"), [(0, 0), (base.GC_AFTER_BYTES, 0), (base.GC_AFTER_BYTES + 1, 1)])
async def test_gc_runs_after_a_board_whose_body_exceeded_the_threshold(monkeypatch, body_bytes, collects):
    calls: list[int] = []
    monkeypatch.setattr(base.gc, "collect", lambda *a: calls.append(1) or 0)

    async def fetch_one(ctx, board):
        return FetchBatch(board.ats, board_id=board.id, complete=True, body_bytes=body_bytes)

    ctx = FetchContext(None, [BoardRef(1, "greenhouse", "a")], [], frozenset(), timedelta(days=1), NOW)
    batches = [b async for b in fetch_boards(ctx, "greenhouse", fetch_one)]
    assert len(batches) == 1 and len(calls) == collects
    assert base.GC_AFTER_BYTES == 5 * 1024 * 1024


async def test_a_utf8_byte_order_mark_is_accepted():
    src = AshbySource()
    body = load("ashby_board.json")
    body["jobs"] = [j for j in body["jobs"] if parser(src)(j) is not None]  # drop the deliberately malformed item
    data = b"\xef\xbb\xbf" + json.dumps(body).encode()
    batch = await stream("ashby", data, chunk=2)  # the mark itself is split across chunks
    assert batch.complete and batch.error is None
    assert len(batch.jobs) == len(body["jobs"])


async def test_jobs_finished_in_the_chunk_with_a_syntax_error_are_kept():
    first = load("ashby_board.json")["jobs"][0]
    data = json.dumps({"jobs": [first]}).encode() + b" garbage"
    batch = await stream("ashby", data, chunk=len(data))  # one chunk: the job and the error arrive together
    assert not batch.complete and batch.error and batch.error.startswith("invalid JSON")
    assert [j.source_job_id for j in batch.jobs] == [str(first["id"])]
