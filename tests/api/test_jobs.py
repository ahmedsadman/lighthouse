from datetime import UTC, datetime, timedelta

import pytest

from lighthouse.models import Job, Run, SearchLocation, UserJob

T0 = datetime(2026, 12, 20, 9, 0, tzinfo=UTC)


async def login(client, make_user, email="u@example.com", **kw):
    kw.setdefault("status", "approved")
    u = await make_user(email=email, **kw)
    r = await client.post("/api/auth/login", json={"email": email, "password": "password123"})
    assert r.status_code == 200
    return u


async def add_job(session, user, n=1, *, kind="remote", label="unspecified", run_id=None, viewed=False, **kw):
    fields = {
        "source": "greenhouse", "source_job_id": f"j{n}", "url": f"https://x.test/{n}",
        "title_raw": f"Raw {n}", "description_z": b"", "content_hash": f"h{n}",
        "first_seen_at": T0, "titles": [f"Title {n}"], "company": "Acme",
    }  # fmt: skip
    fields.update(kw)
    job = Job(**fields)
    session.add(job)
    await session.flush()
    session.add(
        UserJob(
            user_id=user.id, job_id=job.id, match_kind=kind,
            remote_label=label if kind == "remote" else None, run_id=run_id,
            first_shown_at=T0, viewed_at=T0 if viewed else None,
        )
    )  # fmt: skip
    await session.commit()
    return job


async def ids(client, **params):
    r = await client.get("/api/jobs", params=params)
    assert r.status_code == 200
    return [i["id"] for i in r.json()["items"]]


@pytest.mark.parametrize(
    "yoe_min,yoe_max,setting,shown",
    [(5, None, 5, True), (3, 5, 5, True), (7, None, 5, True), (2, None, 5, False),
     (1, 3, 5, False), (None, None, 5, True), (2, None, None, True)],
)  # fmt: skip
async def test_min_yoe_rule(client, make_user, session, yoe_min, yoe_max, setting, shown):
    u = await login(client, make_user, min_yoe=setting)
    j = await add_job(session, u, yoe_min=yoe_min, yoe_max=yoe_max)
    r = await client.get("/api/jobs")
    assert (j.id in [i["id"] for i in r.json()["items"]]) is shown
    assert r.json()["total"] == (1 if shown else 0)


async def test_sorted_newest_first_with_first_seen_fallback(client, make_user, session):
    u = await login(client, make_user)
    a = await add_job(session, u, 1, posted_at=T0 + timedelta(days=1))
    b = await add_job(session, u, 2, posted_at=None, first_seen_at=T0 + timedelta(days=3))
    c = await add_job(session, u, 3, posted_at=T0 + timedelta(days=2))
    d = await add_job(session, u, 4, posted_at=T0 + timedelta(days=2))
    assert await ids(client) == [b.id, d.id, c.id, a.id]


async def test_pagination_total(client, make_user, session):
    u = await login(client, make_user)
    js = [await add_job(session, u, n, posted_at=T0 + timedelta(days=n)) for n in range(1, 6)]
    r = await client.get("/api/jobs", params={"limit": 2, "offset": 2})
    body = r.json()
    assert body["total"] == 5
    assert [i["id"] for i in body["items"]] == [js[2].id, js[1].id]
    assert (await client.get("/api/jobs", params={"limit": 0})).status_code == 422
    assert (await client.get("/api/jobs", params={"limit": 201})).status_code == 422
    assert (await client.get("/api/jobs", params={"offset": -1})).status_code == 422


async def test_hide_viewed(client, make_user, session):
    u = await login(client, make_user)
    await add_job(session, u, 1, viewed=True)
    b = await add_job(session, u, 2)
    assert len(await ids(client)) == 2
    assert await ids(client, hide_viewed="true") == [b.id]
    r = await client.get("/api/jobs", params={"hide_viewed": "true"})
    assert r.json()["total"] == 1


async def test_kind_filter(client, make_user, session):
    u = await login(client, make_user)
    rel = await add_job(session, u, 1, kind="relocation")
    rem = await add_job(session, u, 2, kind="remote")
    assert await ids(client, kind="relocation") == [rel.id]
    assert await ids(client, kind="remote") == [rem.id]
    assert len(await ids(client, kind="all")) == 2
    assert (await client.get("/api/jobs", params={"kind": "bogus"})).status_code == 422


async def test_new_flag_only_latest_run_unviewed(client, make_user, session):
    u = await login(client, make_user)
    old = Run(trigger="scheduled", status="ok", finished_at=T0)
    new = Run(trigger="scheduled", status="partial", finished_at=T0 + timedelta(days=2))
    running = Run(trigger="manual", status="running")
    session.add_all([old, new, running])
    await session.commit()
    a = await add_job(session, u, 1, run_id=old.id)
    b = await add_job(session, u, 2, run_id=new.id)
    c = await add_job(session, u, 3, run_id=new.id, viewed=True)
    d = await add_job(session, u, 4, run_id=running.id)
    items = {i["id"]: i for i in (await client.get("/api/jobs")).json()["items"]}
    assert [items[x.id]["new"] for x in (a, b, c, d)] == [False, True, False, False]
    assert items[c.id]["viewed"] is True


async def test_no_finished_run_means_nothing_new(client, make_user, session):
    u = await login(client, make_user)
    await add_job(session, u, 1)
    assert (await client.get("/api/jobs")).json()["items"][0]["new"] is False


async def test_badge_relocation_visa_for_arbeitnow_tag(client, make_user, session):
    u = await login(client, make_user)
    tag = await add_job(session, u, 1, kind="relocation", source_tags=["arbeitnow_visa"])
    yes = await add_job(session, u, 2, kind="relocation", visa_sponsorship="yes")
    plain = await add_job(session, u, 3, kind="relocation", visa_sponsorship="no")
    ww = await add_job(session, u, 4, kind="remote", label="worldwide")
    reg = await add_job(session, u, 5, kind="remote", label="your_region")
    un = await add_job(session, u, 6, kind="remote", label="unspecified")
    items = {i["id"]: i for i in (await client.get("/api/jobs")).json()["items"]}
    assert [items[x.id]["badge"] for x in (tag, yes, plain, ww, reg, un)] == [
        "relocation_visa", "relocation_visa", "relocation", "worldwide", "your_region", "unspecified",
    ]  # fmt: skip
    assert items[ww.id]["remote_label"] == "worldwide" and items[plain.id]["remote_label"] is None


async def test_closed_flag(client, make_user, session):
    u = await login(client, make_user)
    a = await add_job(session, u, 1, closed_at=T0)
    b = await add_job(session, u, 2)
    items = {i["id"]: i for i in (await client.get("/api/jobs")).json()["items"]}
    assert items[a.id]["closed"] is True and items[b.id]["closed"] is False


async def test_extra_roles(client, make_user, session):
    u = await login(client, make_user)
    a = await add_job(session, u, 1, titles=["A", "B", "C"])
    b = await add_job(session, u, 2, titles=["Only"])
    c = await add_job(session, u, 3, titles=None)
    items = {i["id"]: i for i in (await client.get("/api/jobs")).json()["items"]}
    assert (items[a.id]["title"], items[a.id]["extra_roles"]) == ("A", 2)
    assert items[b.id]["extra_roles"] == 0
    assert (items[c.id]["title"], items[c.id]["extra_roles"]) == ("Raw 3", 0)


async def test_row_shape_and_fallbacks(client, make_user, session):
    u = await login(client, make_user)
    a = await add_job(
        session, u, 1, posted_at=None, posted_at_approx=True, first_seen_at=T0, requirements=["Python"],
        yoe_min=2, yoe_max=4,
        locations=[{"city": "Berlin", "country": "DE"}, {"city": None, "country": "FR"}],
    )  # fmt: skip
    b = await add_job(session, u, 2, locations=[{"city": None, "country": "FR"}])
    c = await add_job(session, u, 3, titles=None, company=None, company_raw="Raw Co",
                      locations=None, location_raw="Somewhere", source="hn")  # fmt: skip
    d = await add_job(session, u, 4, locations=[], location_raw=None)
    items = {i["id"]: i for i in (await client.get("/api/jobs")).json()["items"]}
    ra = items[a.id]
    assert set(ra) == {
        "id", "url", "posted_at", "posted_at_approx", "title", "extra_roles", "company", "location",
        "match_kind", "badge", "remote_label", "requirements", "yoe_min", "yoe_max", "source",
        "source_label", "viewed", "closed", "new", "place", "locations_count", "work_mode", "remote_scope_type",
        "remote_scope_count",
    }  # fmt: skip
    assert ra["location"] == "Berlin, DE" and ra["requirements"] == ["Python"]
    assert ra["posted_at"].startswith("2026-12-20T09:00:00") and ra["posted_at_approx"] is True
    assert ra["posted_at"].endswith(("Z", "+00:00")) and ra["source_label"] == "Greenhouse"
    # no source date: the first-seen date is sent, flagged approximate
    assert items[b.id]["location"] == "FR" and items[b.id]["posted_at"].startswith("2026-12-20T09:00:00")
    assert items[c.id]["company"] == "Raw Co" and items[c.id]["location"] == "Somewhere"
    assert items[c.id]["requirements"] == [] and items[c.id]["source_label"] == "Hacker News"
    assert items[d.id]["location"] == ""


async def test_view_and_unview_idempotent(client, make_user, session):
    u = await login(client, make_user)
    j = await add_job(session, u, 1)
    for _ in range(2):
        assert (await client.post(f"/api/jobs/{j.id}/view")).status_code == 204
    assert (await client.get("/api/jobs")).json()["items"][0]["viewed"] is True
    for _ in range(2):
        assert (await client.delete(f"/api/jobs/{j.id}/view")).status_code == 204
    assert (await client.get("/api/jobs")).json()["items"][0]["viewed"] is False


async def test_view_keeps_first_viewed_timestamp(client, make_user, session, fixed_now):
    u = await login(client, make_user)
    j = await add_job(session, u, 1)
    await client.post(f"/api/jobs/{j.id}/view")
    fixed_now.advance(hours=1)
    await client.post(f"/api/jobs/{j.id}/view")
    uj = await session.get(UserJob, (u.id, j.id))
    assert uj.viewed_at == datetime(2026, 12, 28, 9, 0, tzinfo=UTC)


async def test_view_missing_job_404(client, make_user, session):
    u = await login(client, make_user)
    other = await make_user(email="o@example.com")
    j = await add_job(session, other, 1)
    assert (await client.post("/api/jobs/9999/view")).status_code == 404
    assert (await client.delete("/api/jobs/9999/view")).status_code == 404
    assert (await client.post(f"/api/jobs/{j.id}/view")).status_code == 404  # someone else's row
    assert u.id != other.id


async def test_other_users_rows_not_listed(client, make_user, session):
    u = await login(client, make_user)
    other = await make_user(email="o@example.com")
    await add_job(session, other, 1)
    mine = await add_job(session, u, 2)
    assert await ids(client) == [mine.id]


async def test_pending_user_gets_empty_list(client, make_user, session):
    u = await login(client, make_user, status="pending")
    await add_job(session, u, 1)
    assert (await client.get("/api/jobs")).json() == {"items": [], "total": 0, "new_count": 0, "new_since": None}


async def test_requires_auth_and_active(client, make_user):
    assert (await client.get("/api/jobs")).status_code == 401
    assert (await client.post("/api/jobs/1/view")).status_code == 401
    await login(client, make_user, status="suspended")
    assert (await client.get("/api/jobs")).status_code == 403


# ─── UI overhaul: summary fields, search, detail, bulk seen ──


async def test_row_summary_fields(client, make_user, session):
    u = await login(client, make_user)
    many = [{"city": None, "country": c} for c in ("US", "CA", "BD", "IN", "PK")]
    a = await add_job(session, u, 1, kind="remote", label="your_region", work_mode="remote",
                      remote_scope_type="countries", remote_scope_values=["US", "CA", "BD", "IN", "PK"],
                      locations=many)  # fmt: skip
    b = await add_job(session, u, 2, kind="relocation", work_mode="hybrid", locations=None)
    items = {i["id"]: i for i in (await client.get("/api/jobs")).json()["items"]}
    ra, rb = items[a.id], items[b.id]
    assert ra["place"] == {"city": None, "country": "US"} and ra["locations_count"] == 5
    assert (ra["work_mode"], ra["remote_scope_type"], ra["remote_scope_count"]) == ("remote", "countries", 5)
    assert rb["place"] is None and rb["locations_count"] == 0
    assert (rb["work_mode"], rb["remote_scope_type"], rb["remote_scope_count"]) == ("hybrid", None, 0)


async def test_place_prefers_a_target_location(client, make_user, session):
    u = await login(client, make_user)
    session.add_all([SearchLocation(user_id=u.id, country="GB", city="London"),
                     SearchLocation(user_id=u.id, country="DE", city=None)])  # fmt: skip
    await session.commit()
    ny_london = [{"city": "New York", "country": "US"}, {"city": "London", "country": "GB"}]
    a = await add_job(session, u, 1, kind="relocation", locations=ny_london)
    b = await add_job(session, u, 2, kind="relocation",
                      locations=[{"city": "Paris", "country": "FR"}, {"city": "Munich", "country": "de"}])  # fmt: skip
    c = await add_job(session, u, 3, kind="relocation", locations=[{"city": "Paris", "country": "FR"}])
    items = {i["id"]: i for i in (await client.get("/api/jobs")).json()["items"]}
    assert items[a.id]["place"] == {"city": "London", "country": "GB"}
    assert items[a.id]["location"] == "London, GB"
    assert items[b.id]["place"] == {"city": "Munich", "country": "DE"}
    assert items[c.id]["place"] == {"city": "Paris", "country": "FR"}


async def test_search_q_matches_title_or_company_case_insensitively(client, make_user, session):
    u = await login(client, make_user)
    a = await add_job(session, u, 1, titles=["Senior Backend Engineer"], company="Wayve")
    b = await add_job(session, u, 2, titles=["Designer", "Staff BACKEND dev"], company="Acme")
    c = await add_job(session, u, 3, titles=None, title_raw="Data Scientist", company=None, company_raw="Backendly")
    d = await add_job(session, u, 4, titles=["Data Analyst"], company="Jane Street", kind="relocation")
    assert sorted(await ids(client, q="backend")) == sorted([a.id, b.id, c.id])
    assert await ids(client, q="  WAYVE ") == [a.id]
    assert await ids(client, q="data", kind="relocation") == [d.id]
    assert sorted(await ids(client, q="")) == sorted([a.id, b.id, c.id, d.id])
    assert await ids(client, q="100%") == []
    r = await client.get("/api/jobs", params={"q": "backend"})
    assert r.json()["total"] == 3
    assert (await client.get("/api/jobs", params={"q": "x" * 201})).status_code == 422


async def test_search_like_wildcards_are_literal(client, make_user, session):
    u = await login(client, make_user)
    a = await add_job(session, u, 1, titles=["C_plus engineer"])
    await add_job(session, u, 2, titles=["Cxplus engineer"])
    assert await ids(client, q="c_plus") == [a.id]


async def test_new_count_and_new_since(client, make_user, session):
    u = await login(client, make_user)
    run = Run(trigger="scheduled", status="ok", finished_at=T0 + timedelta(days=2))
    session.add(run)
    await session.commit()
    await add_job(session, u, 1, run_id=run.id, kind="remote")
    await add_job(session, u, 2, run_id=run.id, kind="relocation")
    await add_job(session, u, 3, run_id=run.id, viewed=True)
    await add_job(session, u, 4)
    body = (await client.get("/api/jobs", params={"limit": 1})).json()
    assert body["new_count"] == 2 and body["new_since"].startswith("2026-12-22T09:00:00")
    assert (await client.get("/api/jobs", params={"kind": "relocation"})).json()["new_count"] == 1


async def test_no_run_means_no_new_since(client, make_user, session):
    u = await login(client, make_user)
    await add_job(session, u, 1)
    body = (await client.get("/api/jobs")).json()
    assert body["new_count"] == 0 and body["new_since"] is None


async def test_job_detail(client, make_user, session):
    u = await login(client, make_user)
    run = Run(trigger="scheduled", status="ok", finished_at=T0)
    session.add(run)
    await session.commit()
    j = await add_job(
        session, u, 1, kind="relocation", run_id=run.id, titles=["Staff Engineer", "Principal Engineer"],
        company="Wayve", locations=[{"city": "London", "country": "GB"}], location_raw="London, UK (hybrid)",
        work_mode="hybrid", remote_scope_type=None, remote_scope_values=None, visa_sponsorship="yes",
        relocation_support=True, evidence={"relocation": "We help you move", "visa": "Visa sponsorship available"},
        requirements=["Python", "PyTorch", "Go", "Rust"], yoe_min=5, yoe_max=None, source="arbeitnow",
        posted_at=T0, closed_at=None,
    )  # fmt: skip
    r = await client.get(f"/api/jobs/{j.id}")
    assert r.status_code == 200
    d = r.json()
    assert d["titles"] == ["Staff Engineer", "Principal Engineer"] and d["company"] == "Wayve"
    assert d["locations"] == [{"city": "London", "country": "GB"}] and d["location_raw"] == "London, UK (hybrid)"
    assert (d["work_mode"], d["remote_scope_type"], d["remote_scope_values"]) == ("hybrid", None, [])
    assert d["evidence"] == {"relocation": "We help you move", "visa": "Visa sponsorship available",
                             "listed_with_visa": False}
    assert d["visa_sponsorship"] == "yes" and d["relocation_support"] is True
    assert d["requirements"] == ["Python", "PyTorch", "Go", "Rust"] and (d["yoe_min"], d["yoe_max"]) == (5, None)
    assert (d["source"], d["source_label"], d["url"]) == ("arbeitnow", "Arbeitnow", "https://x.test/1")
    assert d["posted_at"].startswith("2026-12-20T09:00:00") and d["posted_at_approx"] is False
    assert (d["match_kind"], d["badge"], d["remote_label"]) == ("relocation", "relocation_visa", None)
    assert (d["viewed"], d["closed"], d["new"]) == (False, False, True)


async def test_job_detail_fallbacks(client, make_user, session):
    u = await login(client, make_user)
    j = await add_job(session, u, 1, kind="remote", label="worldwide", titles=None, company=None,
                      company_raw="Raw Co", locations=None, location_raw=None, evidence=None,
                      remote_scope_type="countries", remote_scope_values=["DE", "FR"], requirements=None)  # fmt: skip
    d = (await client.get(f"/api/jobs/{j.id}")).json()
    assert d["titles"] == ["Raw 1"] and d["company"] == "Raw Co" and d["locations"] == []
    assert d["location_raw"] is None and d["evidence"] == {"relocation": None, "visa": None, "listed_with_visa": False}
    assert d["remote_scope_values"] == ["DE", "FR"] and d["requirements"] == []


async def test_job_detail_says_when_the_source_lists_visa_sponsorship(client, make_user, session):
    u = await login(client, make_user)
    j = await add_job(session, u, 1, kind="relocation", label=None, source="arbeitnow",
                      source_tags=["arbeitnow_visa"], evidence=None)
    d = (await client.get(f"/api/jobs/{j.id}")).json()
    assert d["evidence"]["listed_with_visa"] is True


async def test_job_detail_only_for_own_list(client, make_user, session):
    await login(client, make_user)
    other = await make_user(email="o@example.com")
    j = await add_job(session, other, 1)
    assert (await client.get(f"/api/jobs/{j.id}")).status_code == 404
    assert (await client.get("/api/jobs/9999")).status_code == 404


async def test_job_detail_requires_active(client, make_user, session):
    assert (await client.get("/api/jobs/1")).status_code == 401
    u = await login(client, make_user, status="suspended")
    j = await add_job(session, u, 1)
    assert (await client.get(f"/api/jobs/{j.id}")).status_code == 403


async def test_view_new_marks_only_new_matching_jobs(client, make_user, session):
    u = await login(client, make_user)
    run = Run(trigger="scheduled", status="ok", finished_at=T0)
    session.add(run)
    await session.commit()
    a = await add_job(session, u, 1, run_id=run.id, kind="remote")
    b = await add_job(session, u, 2, run_id=run.id, kind="relocation")
    c = await add_job(session, u, 3, kind="remote")  # not from the latest run
    r = await client.post("/api/jobs/view-new", params={"kind": "remote"})
    assert r.status_code == 200 and r.json() == {"job_ids": [a.id]}
    items = {i["id"]: i for i in (await client.get("/api/jobs")).json()["items"]}
    assert [items[x.id]["viewed"] for x in (a, b, c)] == [True, False, False]
    r = await client.post("/api/jobs/view-new")
    assert r.json() == {"job_ids": [b.id]}


async def test_view_new_without_run_marks_nothing(client, make_user, session):
    u = await login(client, make_user)
    await add_job(session, u, 1)
    assert (await client.post("/api/jobs/view-new")).json() == {"job_ids": []}


async def test_unview_many_only_touches_own_rows(client, make_user, session):
    u = await login(client, make_user)
    other = await make_user(email="o@example.com")
    a = await add_job(session, u, 1, viewed=True)
    b = await add_job(session, u, 2, viewed=True)
    theirs = await add_job(session, other, 3, viewed=True)
    r = await client.post("/api/jobs/unview", json={"job_ids": [a.id, theirs.id, 9999]})
    assert r.status_code == 204
    items = {i["id"]: i for i in (await client.get("/api/jobs")).json()["items"]}
    assert (items[a.id]["viewed"], items[b.id]["viewed"]) == (False, True)
    assert (await session.get(UserJob, (other.id, theirs.id), populate_existing=True)).viewed_at is not None
    assert (await client.post("/api/jobs/unview", json={"job_ids": list(range(1001))})).status_code == 422


async def test_bulk_routes_require_active(client, make_user):
    assert (await client.post("/api/jobs/view-new")).status_code == 401
    assert (await client.post("/api/jobs/unview", json={"job_ids": []})).status_code == 401
