"""`fetch_boards`: one board at a time by default (flat memory), a bounded pool when FETCH_CONCURRENCY > 1."""

import asyncio
from contextlib import aclosing
from datetime import UTC, datetime, timedelta

import pytest

from lighthouse.sources.base import BoardRef, FetchBatch, FetchContext, fetch_boards

NOW = datetime(2026, 12, 28, 9, 0, tzinfo=UTC)


class InstrumentedFetch:
    """Fake `fetch_one` that records which boards started and how many requests were in flight at once."""

    def __init__(self, steps: int = 3, fail: frozenset[int] = frozenset()):
        self.steps, self.fail = steps, fail
        self.started: list[int] = []
        self.in_flight = 0
        self.max_in_flight = 0

    async def __call__(self, ctx: FetchContext, board: BoardRef) -> FetchBatch:
        self.started.append(board.id)
        self.in_flight += 1
        self.max_in_flight = max(self.max_in_flight, self.in_flight)
        try:
            for _ in range(self.steps):  # yield to the loop like a real request would
                await asyncio.sleep(0)
            if board.id in self.fail:
                raise RuntimeError("boom")
        finally:
            self.in_flight -= 1
        return FetchBatch(board.ats, board_id=board.id, complete=True)


def ctx_for(boards: list[BoardRef], concurrency: int = 1) -> FetchContext:
    return FetchContext(None, boards, [], frozenset(), timedelta(days=1), NOW, board_concurrency=concurrency)


def boards_(n: int, ats: str = "greenhouse") -> list[BoardRef]:
    return [BoardRef(i, ats, f"b{i}") for i in range(1, n + 1)]


async def test_default_is_one_board_at_a_time_with_no_tasks_created_up_front():
    boards = boards_(30) + [BoardRef(99, "ashby", "other")]
    fetch = InstrumentedFetch()
    ctx = ctx_for(boards)
    assert ctx.board_concurrency == 1  # the default
    tasks_before = len(asyncio.all_tasks())
    seen: list[int] = []
    async for batch in fetch_boards(ctx, "greenhouse", fetch):
        # The next board is not fetched (nor scheduled) until the consumer has handled this one.
        assert len(asyncio.all_tasks()) == tasks_before
        for _ in range(10):  # the consumer "stores" the batch; nothing must run in the background
            await asyncio.sleep(0)
        assert fetch.started == [b.id for b in boards[: len(seen) + 1]]
        seen.append(batch.board_id)
    assert seen == list(range(1, 31))
    assert fetch.max_in_flight == 1


async def test_sequential_failing_board_yields_error_batch_and_continues():
    fetch = InstrumentedFetch(fail=frozenset({2}))
    batches = [b async for b in fetch_boards(ctx_for(boards_(3)), "greenhouse", fetch)]
    assert [b.board_id for b in batches] == [1, 2, 3]
    assert not batches[1].complete and "RuntimeError" in batches[1].error


@pytest.mark.parametrize("concurrency", [2, 4])
async def test_pool_is_bounded_in_flight_and_in_buffered_batches(concurrency):
    boards = boards_(60)
    fetch = InstrumentedFetch()
    seen: list[int] = []
    async for batch in fetch_boards(ctx_for(boards, concurrency), "greenhouse", fetch):
        for _ in range(50):  # a slow consumer: workers must stall instead of piling up finished batches
            await asyncio.sleep(0)
        assert len(fetch.started) - len(seen) <= 2 * concurrency + 1
        seen.append(batch.board_id)
    assert sorted(seen) == [b.id for b in boards]
    assert 1 < fetch.max_in_flight <= concurrency


async def test_pool_failing_board_yields_error_batch():
    fetch = InstrumentedFetch(fail=frozenset({5}))
    batches = {b.board_id: b async for b in fetch_boards(ctx_for(boards_(8), 3), "greenhouse", fetch)}
    assert set(batches) == set(range(1, 9))
    assert not batches[5].complete and "RuntimeError" in batches[5].error


async def test_pool_workers_are_cancelled_when_the_consumer_stops_early():
    tasks_before = len(asyncio.all_tasks())
    async with aclosing(fetch_boards(ctx_for(boards_(40), 4), "greenhouse", InstrumentedFetch())) as stream:
        async for _ in stream:
            break
    await asyncio.sleep(0)
    assert len(asyncio.all_tasks()) == tasks_before


async def test_non_positive_concurrency_falls_back_to_sequential():
    fetch = InstrumentedFetch()
    [b async for b in fetch_boards(ctx_for(boards_(5), 0), "greenhouse", fetch)]
    assert fetch.max_in_flight == 1


class PoisonBoard:
    """A board-list entry that blows up when the board generator inspects it (outside `guarded`)."""

    @property
    def ats(self) -> str:
        raise RuntimeError("corrupt board list")


@pytest.mark.parametrize("concurrency", [1, 2, 4])
async def test_error_in_the_board_list_ends_the_stream_and_surfaces(concurrency):
    boards = [*boards_(3), PoisonBoard(), *[BoardRef(i, "greenhouse", f"b{i}") for i in range(4, 7)]]
    seen: list[int] = []

    async def consume() -> None:
        async for batch in fetch_boards(ctx_for(boards, concurrency), "greenhouse", InstrumentedFetch()):
            seen.append(batch.board_id)

    tasks_before = len(asyncio.all_tasks())
    with pytest.raises(RuntimeError, match="corrupt board list"):
        await asyncio.wait_for(consume(), timeout=1.0)  # never hangs waiting for a worker's end-of-work signal
    assert sorted(seen) == [1, 2, 3]  # boards handed out before the error are still delivered
    await asyncio.sleep(0)
    assert len(asyncio.all_tasks()) == tasks_before
