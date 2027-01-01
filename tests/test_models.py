import os
import subprocess
import sys
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy.exc import IntegrityError

from lighthouse import clock
from lighthouse.db import Base
from lighthouse.models import Job, User

ROOT = Path(__file__).resolve().parent.parent


async def table_names(engine):
    async with engine.connect() as c:
        return await c.run_sync(lambda sc: sa.inspect(sc).get_table_names())


async def pragma(engine, name):
    async with engine.connect() as c:
        return (await c.execute(sa.text(f"PRAGMA {name}"))).scalar()


async def test_all_tables_created(engine):
    names = set(await table_names(engine))
    assert names >= {
        "users",
        "sessions",
        "user_citizenships",
        "search_locations",
        "search_titles",
        "title_chips",
        "title_word_counts",
        "ats_boards",
        "jobs",
        "purged_jobs",
        "runs",
        "user_jobs",
        "app_state",
    }


async def test_user_status_check_rejects_unknown(session):
    session.add(User(email="a@b.c", password_hash="x", status="weird"))
    with pytest.raises(IntegrityError):
        await session.flush()


async def test_email_unique_case_insensitive(session):
    session.add(User(email="A@b.c", password_hash="x"))
    await session.flush()
    session.add(User(email="a@B.C", password_hash="x"))
    with pytest.raises(IntegrityError):
        await session.flush()


async def test_job_defaults_and_unique(session):
    kw = dict(source="s", source_job_id="1", url="u", title_raw="t", description_z=b"z", content_hash="h")
    session.add(Job(**kw))
    await session.flush()
    j = (await session.execute(sa.select(Job))).scalar_one()
    assert (j.gate_status, j.cls_status, j.cls_attempts, j.source_tags) == ("pending", "pending", 0, [])
    session.add(Job(**kw))
    with pytest.raises(IntegrityError):
        await session.flush()


async def test_nullable_json_none_is_sql_null(session):
    from lighthouse.models import Run

    session.add(
        Job(
            source="s",
            source_job_id="1",
            url="u",
            title_raw="t",
            description_z=b"z",
            content_hash="h",
            evidence=None,
            locations=None,
        )
    )
    session.add(Run(trigger="manual", details=None))
    await session.flush()
    for tbl, col in (("jobs", "evidence"), ("jobs", "locations"), ("runs", "details")):
        n = (await session.execute(sa.text(f"SELECT count(*) FROM {tbl} WHERE {col} IS NULL"))).scalar()
        assert n == 1, (tbl, col)


async def test_datetimes_roundtrip_as_utc(session, fixed_now):
    session.add(User(email="a@b.c", password_hash="x", approved_at=clock.utcnow()))
    await session.flush()
    session.expire_all()
    u = (await session.execute(sa.select(User))).scalar_one()
    assert u.approved_at == fixed_now.now and u.approved_at.tzinfo is not None
    assert u.created_at.tzinfo is not None


async def test_pragmas(engine):
    assert await pragma(engine, "foreign_keys") == 1
    assert await pragma(engine, "journal_mode") == "wal"
    assert await pragma(engine, "busy_timeout") == 5000


def test_fixed_now_advances(fixed_now):
    t0 = clock.utcnow()
    assert t0.isoformat() == "2026-12-28T09:00:00+00:00"
    fixed_now.advance(minutes=31)
    assert (clock.utcnow() - t0).total_seconds() == 31 * 60


def test_migration_matches_models(tmp_path):
    db = tmp_path / "mig.db"
    env = {"DATABASE_URL": f"sqlite+aiosqlite:///{db}", "PATH": os.environ["PATH"]}
    r = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"], cwd=ROOT, env=env, capture_output=True, text=True
    )
    assert r.returncode == 0, r.stderr
    eng = sa.create_engine(f"sqlite:///{db}")
    with eng.connect() as conn:
        diff = compare_metadata(
            MigrationContext.configure(conn, opts={"compare_type": True, "compare_server_default": False}),
            Base.metadata,
        )
    assert diff == []
    # expression/partial indexes cannot be reflected by alembic on SQLite, so check them directly
    with eng.connect() as conn:
        idx = dict(conn.execute(sa.text("SELECT name, sql FROM sqlite_master WHERE type='index'")).all())
    for name in (
        "ix_jobs_age",
        "ux_search_locations",
        "ix_jobs_pending",
        "ix_user_jobs_job",
        "ix_jobs_duplicate_of",
        "ux_runs_one_active",
    ):
        assert name in idx
    assert "COALESCE(posted_at, first_seen_at)" in idx["ix_jobs_age"]
    assert "WHERE cls_status = 'pending'" in idx["ix_jobs_pending"]
    assert "WHERE status IN ('queued', 'running')" in idx["ux_runs_one_active"]


def test_lookup_indexes_declared():
    from lighthouse.models import Job, UserJob

    assert {"ix_user_jobs_job"} <= {i.name for i in UserJob.__table__.indexes}
    assert {"ix_jobs_duplicate_of"} <= {i.name for i in Job.__table__.indexes}
    assert [c.name for c in next(i for i in UserJob.__table__.indexes if i.name == "ix_user_jobs_job").columns] == [
        "job_id"
    ]
    assert [c.name for c in next(i for i in Job.__table__.indexes if i.name == "ix_jobs_duplicate_of").columns] == [
        "duplicate_of"
    ]


def _alembic(db, *args):
    env = {"DATABASE_URL": f"sqlite+aiosqlite:///{db}", "PATH": os.environ["PATH"]}
    r = subprocess.run([sys.executable, "-m", "alembic", *args], cwd=ROOT, env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def test_migration_0002_keeps_boards_and_accepts_discovered(tmp_path):
    """0001 is already applied on running installs: 0002 must upgrade them in place without losing rows."""
    db = tmp_path / "old.db"
    _alembic(db, "upgrade", "0001")
    eng = sa.create_engine(f"sqlite:///{db}")
    with eng.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO ats_boards (id, ats, slug, host, origin, active, last_fetched_at, consecutive_failures) "
                "VALUES (7, 'lever', 'palantir', 'eu', 'manual', 0, '2026-12-20 10:00:00', 2), "
                "(9, 'greenhouse', 'stripe', 'global', 'dataset', 1, NULL, 0)"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO jobs (source, source_job_id, url, title_raw, description_z, content_hash, ats_board_id) "
                "VALUES ('lever', 'j1', 'u', 't', x'00', 'h', 7)"
            )
        )
    eng.dispose()
    _alembic(db, "upgrade", "head")
    eng = sa.create_engine(f"sqlite:///{db}")
    with eng.begin() as conn:
        rows = conn.execute(sa.text("SELECT * FROM ats_boards ORDER BY id")).all()
        assert [tuple(r) for r in rows] == [
            (7, "lever", "palantir", "eu", "manual", 0, "2026-12-20 10:00:00", 2),
            (9, "greenhouse", "stripe", "global", "dataset", 1, None, 0),
        ]
        assert conn.execute(sa.text("SELECT ats_board_id FROM jobs")).scalar() == 7
        jobs_sql = conn.execute(sa.text("SELECT sql FROM sqlite_master WHERE name = 'jobs'")).scalar()
        assert "REFERENCES ats_boards" in jobs_sql
        conn.execute(sa.text("INSERT INTO ats_boards (ats, slug, origin) VALUES ('ashby', 'ramp', 'discovered')"))
        conn.execute(sa.text("INSERT INTO app_state (key, value, updated_at) VALUES ('k', 'v', '2026-12-29')"))
    with pytest.raises(IntegrityError), eng.begin() as conn:
        conn.execute(sa.text("INSERT INTO ats_boards (ats, slug, origin) VALUES ('ashby', 'x', 'weird')"))
    with pytest.raises(IntegrityError), eng.begin() as conn:
        conn.execute(sa.text("INSERT INTO ats_boards (ats, slug, origin) VALUES ('ashby', 'ramp', 'manual')"))
    with pytest.raises(IntegrityError), eng.begin() as conn:
        conn.execute(sa.text("INSERT INTO ats_boards (ats, slug, origin) VALUES ('workable', 'x', 'manual')"))
    eng.dispose()


def test_migration_0004_adds_focus_to_existing_users(tmp_path):
    """0003 is applied on running installs: 0004 adds users.focus in place, 'both' for every existing user."""
    db = tmp_path / "old.db"
    _alembic(db, "upgrade", "0003")
    eng = sa.create_engine(f"sqlite:///{db}")
    with eng.begin() as conn:
        conn.execute(sa.text("INSERT INTO users (id, email, password_hash, min_yoe) VALUES (3, 'a@b.co', 'h', 2)"))
    eng.dispose()
    _alembic(db, "upgrade", "head")
    eng = sa.create_engine(f"sqlite:///{db}")
    with eng.begin() as conn:
        row = conn.execute(sa.text("SELECT id, email, min_yoe, focus FROM users")).one()
        assert tuple(row) == (3, "a@b.co", 2, "both")
        conn.execute(sa.text("INSERT INTO users (email, password_hash, focus) VALUES ('r@b.co', 'h', 'remote')"))
        conn.execute(sa.text("INSERT INTO users (email, password_hash, focus) VALUES ('m@b.co', 'h', 'relocation')"))
    for bad in ("'abroad'", "NULL"):
        with pytest.raises(IntegrityError), eng.begin() as conn:
            conn.execute(sa.text(f"INSERT INTO users (email, password_hash, focus) VALUES ('x@b.co', 'h', {bad})"))
    eng.dispose()
    _alembic(db, "downgrade", "0003")
    eng = sa.create_engine(f"sqlite:///{db}")
    with eng.begin() as conn:
        cols = [r[1] for r in conn.execute(sa.text("PRAGMA table_info(users)")).all()]
        assert "focus" not in cols and conn.execute(sa.text("SELECT count(*) FROM users")).scalar() == 3
    eng.dispose()


def test_migration_0005_adds_the_index(tmp_path):
    """0005 adds the partial unique index allowing at most one queued or running run; downgrading drops it."""
    db = tmp_path / "old.db"
    _alembic(db, "upgrade", "head")
    eng = sa.create_engine(f"sqlite:///{db}")
    index_sql = sa.text("SELECT sql FROM sqlite_master WHERE type = 'index' AND name = 'ux_runs_one_active'")
    insert = "INSERT INTO runs (trigger, status) VALUES ('scheduled', '{}')"
    with eng.begin() as conn:
        sql = conn.execute(index_sql).scalar()
        assert sql is not None and sql.startswith("CREATE UNIQUE INDEX")
        assert "WHERE status IN ('queued', 'running')" in sql
        conn.execute(sa.text(insert.format("queued")))
        conn.execute(sa.text(insert.format("ok")))
    with pytest.raises(IntegrityError), eng.begin() as conn:
        conn.execute(sa.text(insert.format("running")))
    eng.dispose()
    _alembic(db, "downgrade", "0004")
    eng = sa.create_engine(f"sqlite:///{db}")
    with eng.begin() as conn:
        assert conn.execute(index_sql).scalar() is None
        conn.execute(sa.text(insert.format("running")))
    eng.dispose()


async def test_second_active_run_is_rejected_by_the_database(session):
    from lighthouse.models import Run

    queued = Run(trigger="scheduled", status="queued")
    session.add(queued)
    await session.commit()
    session.add(Run(trigger="manual", status="running"))
    with pytest.raises(IntegrityError):
        await session.commit()
    await session.rollback()
    session.add_all([Run(trigger="manual", status="ok"), Run(trigger="scheduled", status="failed")])
    queued.status = "running"  # claiming the active run is not a second one
    await session.commit()
    session.add(Run(trigger="manual", status="queued"))
    with pytest.raises(IntegrityError):
        await session.commit()


async def test_user_focus_defaults_to_both_and_is_checked(session):
    from lighthouse.models import User

    u = User(email="f@b.co", password_hash="h")
    session.add(u)
    await session.flush()
    assert u.focus == "both"
    session.add(User(email="g@b.co", password_hash="h", focus="abroad"))
    with pytest.raises(IntegrityError):
        await session.flush()


async def test_board_origin_check_accepts_discovered(session):
    from lighthouse.models import AtsBoard

    session.add(AtsBoard(ats="ashby", slug="ramp", origin="discovered"))
    await session.flush()
    session.add(AtsBoard(ats="ashby", slug="x", origin="weird"))
    with pytest.raises(IntegrityError):
        await session.flush()
