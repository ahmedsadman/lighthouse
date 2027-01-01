from datetime import timedelta

from sqlalchemy import select

from lighthouse.models import Job, PurgedJob, Session, User, UserJob
from lighthouse.pipeline.purge import purge_old
from lighthouse.pipeline.store import upsert_jobs
from lighthouse.sources.base import RawJob

R = timedelta(days=90)


def raw(sid, posted=None):
    return RawJob("lever", sid, f"https://x/{sid}", "Eng", "Co", "Berlin", "d", posted, None)


async def test_purge_uses_first_seen_when_undated(session, fixed_now):
    t0 = fixed_now.now
    await upsert_jobs(session, [raw("undated"), raw("old-dated", t0 - timedelta(days=100))], t0)
    # undated one first seen long ago; dated one is old but recently first seen -> still purged by posted_at
    await upsert_jobs(session, [raw("fresh", t0 + timedelta(days=5))], t0)
    now = t0 + timedelta(days=91)
    assert await purge_old(session, now, R) == 2  # undated (first_seen 91d ago) + old-dated
    left = (await session.execute(select(Job.source_job_id))).scalars().all()
    assert left == ["fresh"]
    assert await purge_old(session, now, R) == 0


async def test_purge_cascades_user_jobs_and_records_tombstone(session, fixed_now):
    t0 = fixed_now.now
    ids = await upsert_jobs(session, [raw("1", t0 - timedelta(days=95)), raw("2", t0)], t0)
    u = User(email="a@b.c", password_hash="x")
    session.add(u)
    await session.commit()
    for jid in ids.values():
        session.add(UserJob(user_id=u.id, job_id=jid, match_kind="remote"))
    await session.commit()
    assert await purge_old(session, t0, R) == 1
    assert [uj.job_id for uj in (await session.execute(select(UserJob))).scalars()] == [ids[("lever", "2")]]
    tomb = (await session.execute(select(PurgedJob))).scalars().all()
    assert [(p.source, p.source_job_id, p.purged_at) for p in tomb] == [("lever", "1", t0)]


async def test_purge_batches_over_1000(session, fixed_now):
    t0 = fixed_now.now
    old = t0 - timedelta(days=100)
    await upsert_jobs(session, [raw(str(i), old) for i in range(2300)], t0)
    assert await purge_old(session, t0, R) == 2300
    assert len((await session.execute(select(PurgedJob))).scalars().all()) == 2300


async def test_purge_deletes_expired_sessions(session, fixed_now):
    t0 = fixed_now.now
    u = User(email="a@b.c", password_hash="x")
    session.add(u)
    await session.commit()
    session.add_all(
        [
            Session(id="old", user_id=u.id, expires_at=t0 - timedelta(minutes=1)),
            Session(id="live", user_id=u.id, expires_at=t0 + timedelta(days=1)),
        ]
    )
    await session.commit()
    assert await purge_old(session, t0, R) == 0
    assert (await session.execute(select(Session.id))).scalars().all() == ["live"]
