from sqlalchemy import select

from lighthouse.models import AtsBoard, Job
from lighthouse.pipeline.closure import close_missing, record_board_result
from lighthouse.pipeline.store import touch_seen, upsert_jobs
from lighthouse.sources.base import FetchBatch, RawJob


def raw(sid, board):
    return RawJob("greenhouse", sid, f"https://x/{sid}", "Eng", "Co", "Berlin", "d", None, None, (), board)


async def make_board(session, slug="acme"):
    b = AtsBoard(ats="greenhouse", slug=slug, origin="dataset")
    session.add(b)
    await session.commit()
    return b


async def jobs_by_sid(session):
    return {j.source_job_id: j for j in (await session.execute(select(Job))).scalars()}


async def test_close_missing_marks_only_absent_open_jobs(session, fixed_now):
    b, other = await make_board(session), await make_board(session, "other")
    await upsert_jobs(session, [raw("1", b.id), raw("2", b.id), raw("3", other.id)], fixed_now.now)
    t1 = fixed_now.advance(days=2)
    await upsert_jobs(session, [raw("1", b.id)], t1)
    assert await close_missing(session, b.id, t1) == 1
    js = await jobs_by_sid(session)
    assert js["1"].closed_at is None and js["2"].closed_at == t1 and js["3"].closed_at is None
    assert await close_missing(session, b.id, t1) == 0


async def test_reappearing_job_reopens(session, fixed_now):
    b = await make_board(session)
    await upsert_jobs(session, [raw("1", b.id)], fixed_now.now)
    t1 = fixed_now.advance(days=2)
    await close_missing(session, b.id, t1)
    t2 = fixed_now.advance(days=2)
    await upsert_jobs(session, [raw("1", b.id)], t2)  # unchanged-hash path is touch_seen
    j = (await jobs_by_sid(session))["1"]
    assert j.closed_at is None
    await close_missing(session, b.id, t2)
    await touch_seen(session, [j.id], fixed_now.advance(days=1))
    await session.refresh(j)
    assert j.closed_at is None


async def test_failed_fetch_closes_nothing(session, fixed_now):
    b = await make_board(session)
    await upsert_jobs(session, [raw("1", b.id)], fixed_now.now)
    t1 = fixed_now.advance(days=2)
    await record_board_result(session, FetchBatch("greenhouse", board_id=b.id, status=500, error="HTTP 500"), t1)
    j = (await jobs_by_sid(session))["1"]
    await session.refresh(b)
    assert j.closed_at is None and b.consecutive_failures == 1 and b.active is True and b.last_fetched_at is None


async def test_success_resets_failures_and_stores_host(session, fixed_now):
    b = await make_board(session)
    b.consecutive_failures = 2
    await session.commit()
    await record_board_result(
        session, FetchBatch("greenhouse", board_id=b.id, complete=True, status=200, detected_host="eu"), fixed_now.now
    )
    await session.refresh(b)
    assert b.consecutive_failures == 0 and b.host == "eu" and b.last_fetched_at == fixed_now.now


async def test_board_deactivated_after_3_failures_closes_jobs(session, fixed_now):
    b = await make_board(session)
    await upsert_jobs(session, [raw("1", b.id), raw("2", b.id)], fixed_now.now)
    fail = FetchBatch("greenhouse", board_id=b.id, status=404, error="HTTP 404")
    for _ in range(2):
        await record_board_result(session, fail, fixed_now.advance(days=2))
    assert all(j.closed_at is None for j in (await jobs_by_sid(session)).values())
    t = fixed_now.advance(days=2)
    await record_board_result(session, fail, t)
    await session.refresh(b)
    assert b.active is False and b.consecutive_failures == 3
    js = await jobs_by_sid(session)
    assert all(j.closed_at == t for j in js.values())


async def test_batch_without_board_is_noop(session, fixed_now):
    await record_board_result(session, FetchBatch("himalayas", complete=True), fixed_now.now)
