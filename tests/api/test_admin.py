import sqlite3
from contextlib import closing
from datetime import timedelta

from sqlalchemy import event, func, select

from lighthouse.models import Job, Run, SearchTitle, Session, TitleChip, User


async def login(client, make_user, email="admin@example.com", **kw):
    kw.setdefault("status", "approved")
    kw.setdefault("is_admin", True)
    u = await make_user(email=email, **kw)
    r = await client.post("/api/auth/login", json={"email": email, "password": "password123"})
    assert r.status_code == 200
    return u


async def test_users_pending_first(client, make_user, session, fixed_now):
    await login(client, make_user, created_at=fixed_now.now - timedelta(days=9))
    old = await make_user(email="old@x.com", status="approved", created_at=fixed_now.now - timedelta(days=5))
    new = await make_user(email="new@x.com", status="approved", created_at=fixed_now.now - timedelta(days=1))
    pend = await make_user(email="pend@x.com", status="pending", created_at=fixed_now.now - timedelta(days=8))
    old.last_active_at = fixed_now.now - timedelta(minutes=6)  # within the 7-minute "online" window
    new.last_active_at = fixed_now.now - timedelta(minutes=8)
    session.add(SearchTitle(user_id=old.id, title="Dev"))
    await session.commit()
    r = await client.get("/api/admin/users")
    assert r.status_code == 200
    rows = r.json()
    assert [x["email"] for x in rows] == ["pend@x.com", "new@x.com", "old@x.com", "admin@example.com"]
    assert set(rows[0]) == {
        "id", "email", "status", "is_admin", "residence_country", "created_at",
        "last_active_at", "online", "title_count", "location_count",
    }  # fmt: skip
    by = {x["email"]: x for x in rows}
    assert by["old@x.com"]["online"] is True and by["old@x.com"]["title_count"] == 1
    assert by["new@x.com"]["online"] is False and by["pend@x.com"]["online"] is False
    assert pend.id == by["pend@x.com"]["id"]


async def test_approve_sets_status_and_time(client, make_user, session, fixed_now):
    await login(client, make_user)
    u = await make_user(email="p@x.com", status="pending")
    assert (await client.post(f"/api/admin/users/{u.id}/approve")).status_code == 204
    await session.refresh(u)
    assert u.status == "approved" and u.approved_at == fixed_now.now


async def test_reject_suspend_delete_sessions_and_make_admin(client, make_user, session):
    await login(client, make_user)
    u = await make_user(email="v@x.com", status="approved")
    await client.post("/api/auth/login", json={"email": "v@x.com", "password": "password123"})
    # second login replaced cookie; log admin back in
    await client.post("/api/auth/login", json={"email": "admin@example.com", "password": "password123"})
    n = (await session.execute(select(func.count()).select_from(Session).where(Session.user_id == u.id))).scalar_one()
    assert n == 1
    assert (await client.post(f"/api/admin/users/{u.id}/suspend")).status_code == 204
    await session.refresh(u)
    assert u.status == "suspended"
    n = (await session.execute(select(func.count()).select_from(Session).where(Session.user_id == u.id))).scalar_one()
    assert n == 0
    assert (await client.post(f"/api/admin/users/{u.id}/reject")).status_code == 204
    await session.refresh(u)
    assert u.status == "rejected"
    for _ in range(2):
        assert (await client.post(f"/api/admin/users/{u.id}/make-admin")).status_code == 204
    await session.refresh(u)
    assert u.is_admin is True


async def test_admin_cannot_suspend_self_409(client, make_user):
    me = await login(client, make_user)
    for action in ("suspend", "reject"):
        assert (await client.post(f"/api/admin/users/{me.id}/{action}")).status_code == 409
    assert (await client.delete(f"/api/admin/users/{me.id}")).status_code == 409


async def test_unknown_user_404(client, make_user):
    await login(client, make_user)
    assert (await client.post("/api/admin/users/999/approve")).status_code == 404
    assert (await client.delete("/api/admin/users/999")).status_code == 404
    assert (await client.get("/api/admin/users/999/variants")).status_code == 404


async def test_delete_user_cascades(client, make_user, session):
    await login(client, make_user)
    u = await make_user(email="d@x.com", status="approved")
    session.add(SearchTitle(user_id=u.id, title="Dev"))
    await session.commit()
    assert (await client.delete(f"/api/admin/users/{u.id}")).status_code == 204
    session.expire_all()
    assert (await session.execute(select(func.count()).select_from(SearchTitle))).scalar_one() == 0
    assert (await session.execute(select(func.count()).select_from(User))).scalar_one() == 1


async def _title_with_chips(session, user_id):
    t = SearchTitle(user_id=user_id, title="Engineer")
    session.add(t)
    await session.flush()
    session.add_all(
        [
            TitleChip(title_id=t.id, chip="zeta", chip_normalized="zeta", origin="llm"),
            TitleChip(title_id=t.id, chip="alpha", chip_normalized="alpha", origin="builtin"),
            TitleChip(title_id=t.id, chip="beta", chip_normalized="beta", origin="llm"),
        ]
    )
    await session.commit()
    return t


async def test_variants_visible_to_admin_only(client, make_user, session):
    u = await make_user(email="v@x.com", status="approved")
    t = await _title_with_chips(session, u.id)
    await login(client, make_user, email="plain@x.com", is_admin=False)
    assert (await client.get(f"/api/admin/users/{u.id}/variants")).status_code == 403
    await login(client, make_user)
    r = await client.get(f"/api/admin/users/{u.id}/variants")
    assert r.status_code == 200
    assert r.json() == [
        {
            "title_id": t.id,
            "title": "Engineer",
            "chips": [
                {"chip": "alpha", "origin": "builtin"},
                {"chip": "beta", "origin": "llm"},
                {"chip": "zeta", "origin": "llm"},
            ],
        }
    ]


async def test_regenerate_deletes_llm_chips_only(client, make_user, session):
    u = await make_user(email="v@x.com", status="approved")
    t = await _title_with_chips(session, u.id)
    await login(client, make_user)
    assert (await client.post(f"/api/admin/titles/{t.id}/regenerate")).status_code == 204
    chips = (await session.execute(select(TitleChip.chip, TitleChip.origin))).all()
    assert [tuple(c) for c in chips] == [("alpha", "builtin")]
    assert (await client.post("/api/admin/titles/999/regenerate")).status_code == 404


async def test_run_now_queues_manual(client, make_user, session):
    await login(client, make_user)
    r = await client.post("/api/admin/runs")
    assert r.status_code == 201
    run = await session.get(Run, r.json()["id"])
    assert run.status == "queued" and run.trigger == "manual"


async def test_run_now_twice_409(client, make_user):
    await login(client, make_user)
    assert (await client.post("/api/admin/runs")).status_code == 201
    r = await client.post("/api/admin/runs")
    assert r.status_code == 409 and r.json()["detail"] == "A run is already queued or running"


async def test_run_now_409_when_running(client, make_user, session, fixed_now):
    await login(client, make_user)
    session.add(Run(trigger="scheduled", status="running", started_at=fixed_now.now))
    await session.commit()
    assert (await client.post("/api/admin/runs")).status_code == 409


async def test_create_run_conflict_from_the_index_is_409(client, make_user, session, engine):
    """A worker inserts a run between the busy check and the insert: the unique index turns it into a 409."""
    await login(client, make_user)
    fired = []

    def worker_inserts_after_the_busy_check(conn, cursor, statement, parameters, context, executemany):
        if not fired and statement.startswith("SELECT runs.id") and "runs.status IN" in statement:
            fired.append(statement)
            with closing(sqlite3.connect(engine.url.database)) as other:
                other.execute("INSERT INTO runs (trigger, status) VALUES ('scheduled', 'queued')")
                other.commit()

    event.listen(engine.sync_engine, "after_cursor_execute", worker_inserts_after_the_busy_check)
    try:
        r = await client.post("/api/admin/runs")
    finally:
        event.remove(engine.sync_engine, "after_cursor_execute", worker_inserts_after_the_busy_check)
    assert fired
    assert r.status_code == 409 and r.json()["detail"] == "A run is already queued or running"
    runs = (await session.execute(select(Run.trigger, Run.status))).all()
    assert [tuple(x) for x in runs] == [("scheduled", "queued")]


async def test_runs_list_and_detail(client, make_user, session, fixed_now):
    await login(client, make_user)
    t = fixed_now.now
    session.add_all(
        [
            Run(trigger="scheduled", status="ok", queued_at=t - timedelta(hours=3), started_at=t - timedelta(hours=3),
                finished_at=t - timedelta(hours=3) + timedelta(seconds=90), details={"a": 1}),
            Run(trigger="manual", status="queued", queued_at=t),
        ]
    )  # fmt: skip
    await session.commit()
    rows = (await client.get("/api/admin/runs?limit=20")).json()
    assert [x["status"] for x in rows] == ["queued", "ok"]
    assert rows[1]["duration_seconds"] == 90 and rows[1]["details"] == {"a": 1}
    assert rows[0]["duration_seconds"] is None
    assert len((await client.get("/api/admin/runs?limit=1")).json()) == 1
    one = await client.get(f"/api/admin/runs/{rows[1]['id']}")
    assert one.status_code == 200 and one.json()["id"] == rows[1]["id"]
    assert (await client.get("/api/admin/runs/999")).status_code == 404


async def test_stats_spend_sums_last_30_days(client, make_user, session, fixed_now):
    await login(client, make_user)
    t = fixed_now.now
    session.add_all(
        [
            Run(trigger="scheduled", status="ok", started_at=t - timedelta(days=1), cost_usd=1.5),
            Run(trigger="scheduled", status="ok", started_at=t - timedelta(days=29), cost_usd=2.0),
            Run(trigger="scheduled", status="ok", started_at=t - timedelta(days=31), cost_usd=100.0),
            Run(trigger="manual", status="queued", queued_at=t - timedelta(days=2), cost_usd=0.25),
            Run(trigger="manual", status="failed", queued_at=t - timedelta(days=40), cost_usd=50.0),
        ]
    )
    session.add(Job(source="s", source_job_id="1", url="u", title_raw="t", description_z=b"", content_hash="h"))
    await session.commit()
    body = (await client.get("/api/admin/stats")).json()
    assert body["spend_30d_usd"] == 3.75 and body["runs_30d"] == 3 and body["jobs_stored"] == 1
    assert body["interval_hours"] == 48
    assert body["next_run_at"].startswith("2026-12-29T09:00:00")  # newest scheduled start (12-27) + 48h


async def test_stats_include_company_boards(client, make_user, session, fixed_now):
    from lighthouse.models import AppState, AtsBoard

    await login(client, make_user)
    session.add_all(
        [
            AtsBoard(ats="greenhouse", slug="a", origin="dataset"),
            AtsBoard(ats="greenhouse", slug="b", origin="dataset", active=False),
            AtsBoard(ats="ashby", slug="c", origin="manual"),
            AtsBoard(ats="lever", slug="d", origin="discovered"),
        ]
    )
    old = fixed_now.now - timedelta(days=91)
    session.add(AppState(key="ats_dataset_checked_at", value=fixed_now.now.isoformat(), updated_at=fixed_now.now))
    session.add(AppState(key="ats_dataset_changed_at", value=old.isoformat(), updated_at=old))
    await session.commit()
    boards = (await client.get("/api/admin/stats")).json()["boards"]
    assert boards == {
        "active": 3,
        "total": 4,
        "by_origin": {"dataset": 2, "manual": 1, "discovered": 1},
        "dataset_checked_at": "2026-12-28T09:00:00+00:00",
        "dataset_changed_at": "2026-09-28T09:00:00+00:00",
        "dataset_stale": True,
    }


async def test_stats_boards_never_imported_is_stale_only_when_a_url_is_set(client, make_user, app):
    await login(client, make_user)
    boards = (await client.get("/api/admin/stats")).json()["boards"]
    assert boards["total"] == 0 and boards["dataset_changed_at"] is None and boards["dataset_stale"] is True
    app.state.settings = app.state.settings.model_copy(update={"ats_dataset_url": ""})
    assert (await client.get("/api/admin/stats")).json()["boards"]["dataset_stale"] is False


async def test_non_admin_403(client, make_user):
    await login(client, make_user, is_admin=False)
    for method, url in [
        ("get", "/api/admin/users"),
        ("post", "/api/admin/users/1/approve"),
        ("get", "/api/admin/runs"),
        ("post", "/api/admin/runs"),
        ("get", "/api/admin/stats"),
    ]:
        assert (await getattr(client, method)(url)).status_code == 403


async def test_unauthenticated_401(client):
    assert (await client.get("/api/admin/stats")).status_code == 401


async def test_login_marks_user_online(client, make_user, session, fixed_now):
    admin = await login(client, make_user)
    await session.refresh(admin)
    assert admin.last_active_at == fixed_now.now
    rows = {x["email"]: x for x in (await client.get("/api/admin/users")).json()}
    assert rows["admin@example.com"]["online"] is True
    fixed_now.advance(minutes=7, seconds=1)
    rows = {x["email"]: x for x in (await client.get("/api/admin/users")).json()}
    assert rows["admin@example.com"]["online"] is False


async def test_stats_share_the_source_labels_with_jobs(client, make_user):
    from lighthouse.api.source_labels import SOURCE_LABELS

    await login(client, make_user)
    labels = (await client.get("/api/admin/stats")).json()["source_labels"]
    assert labels == SOURCE_LABELS
    assert labels["wwr"] == "We Work Remotely" and labels["hn"] == "Hacker News"
