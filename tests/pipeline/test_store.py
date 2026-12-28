import zlib
from datetime import timedelta

from sqlalchemy import select

from lighthouse.models import Job, PurgedJob
from lighthouse.pipeline.store import content_hash, lookup_known, purged_keys, touch_seen, upsert_jobs
from lighthouse.sources.base import RawJob


def raw(sid="1", title="Backend Engineer", desc="Build things", posted=None, source="greenhouse", board=None):
    return RawJob(source, sid, f"https://x/{sid}", title, "Kestrel Pay", "Berlin", desc, posted, None,
                  ("a",), board)


async def test_unchanged_job_only_touched(session, fixed_now):
    t0 = fixed_now.now
    ids = await upsert_jobs(session, [raw()], t0)
    job = await session.get(Job, ids[("greenhouse", "1")])
    job.gate_status, job.cls_status, job.cls_attempts = "passed", "done", 1
    await session.commit()
    known = await lookup_known(session, [("greenhouse", "1")])
    assert known[("greenhouse", "1")] == (job.id, content_hash(raw()))
    t1 = fixed_now.advance(hours=5)
    await touch_seen(session, [job.id], t1)
    await session.refresh(job)
    assert (job.last_seen_at, job.gate_status, job.cls_status, job.first_seen_at) == (t1, "passed", "done", t0)


async def test_changed_job_resets_gate_and_cls(session, fixed_now):
    t0 = fixed_now.now
    ids = await upsert_jobs(session, [raw()], t0)
    job = await session.get(Job, ids[("greenhouse", "1")])
    job.gate_status, job.cls_status, job.cls_attempts = "passed", "done", 2
    job.work_mode, job.yoe_min, job.locations, job.cls_content_hash = "remote", 3, ["x"], "h"
    job.closed_at = t0
    await session.commit()
    t1 = fixed_now.advance(days=1)
    ids2 = await upsert_jobs(session, [raw(desc="New description")], t1)
    assert ids2[("greenhouse", "1")] == job.id
    await session.refresh(job)
    assert job.gate_status == "pending" and job.cls_status == "pending" and job.cls_attempts == 0
    assert job.work_mode is None and job.yoe_min is None and job.locations is None and job.cls_content_hash is None
    assert job.closed_at is None and job.last_seen_at == t1 and job.first_seen_at == t0
    assert job.content_hash == content_hash(raw(desc="New description"))


async def test_description_roundtrips_compressed(session, fixed_now):
    desc = "Ünïcode description " * 50
    ids = await upsert_jobs(session, [raw(desc=desc)], fixed_now.now)
    job = await session.get(Job, ids[("greenhouse", "1")])
    assert zlib.decompress(job.description_z).decode() == desc
    assert job.dedup_key and job.posted_at_approx is True and job.source_tags == ["a"]
    assert job.first_seen_at == job.last_seen_at == fixed_now.now


async def test_posted_at_not_approx_when_dated(session, fixed_now):
    ids = await upsert_jobs(session, [raw(posted=fixed_now.now - timedelta(days=2))], fixed_now.now)
    assert (await session.get(Job, ids[("greenhouse", "1")])).posted_at_approx is False


async def test_lookup_batches_over_500(session, fixed_now):
    jobs = [raw(str(i)) for i in range(1100)]
    await upsert_jobs(session, jobs, fixed_now.now)
    keys = [("greenhouse", str(i)) for i in range(1100)] + [("lever", "nope")]
    known = await lookup_known(session, keys)
    assert len(known) == 1100
    assert len((await session.execute(select(Job))).scalars().all()) == 1100


async def test_purged_key_detected(session, fixed_now):
    session.add(PurgedJob(source="lever", source_job_id="9", purged_at=fixed_now.now))
    await session.commit()
    assert await purged_keys(session, [("lever", "9"), ("lever", "10")]) == {("lever", "9")}
    assert await purged_keys(session, []) == set()


async def test_empty_inputs(session, fixed_now):
    assert await upsert_jobs(session, [], fixed_now.now) == {}
    assert await lookup_known(session, []) == {}
    await touch_seen(session, [], fixed_now.now)


async def test_identical_upsert_preserves_gate_and_cls(session, fixed_now):
    ids = await upsert_jobs(session, [raw()], fixed_now.now)
    job = await session.get(Job, ids[("greenhouse", "1")])
    job.gate_status, job.cls_status, job.work_mode = "passed", "done", "remote"
    await session.commit()
    t1 = fixed_now.advance(days=1)
    assert await upsert_jobs(session, [raw()], t1) == ids
    await session.refresh(job)
    assert (job.gate_status, job.cls_status, job.work_mode, job.last_seen_at) == ("passed", "done", "remote", t1)
