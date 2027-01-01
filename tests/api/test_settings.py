from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select

from lighthouse.matching import geo
from lighthouse.models import Run, SearchLocation, SearchTitle, TitleChip, UserCitizenship

CREDS = {"email": "u@example.com", "password": "password123"}


async def login(client, make_user, email="u@example.com", **kw):
    u = await make_user(email=email, **kw)
    r = await client.post("/api/auth/login", json={"email": email, "password": "password123"})
    assert r.status_code == 200
    return u


async def test_me_shape(client, make_user, session):
    t0 = datetime(2026, 12, 20, 9, 0, tzinfo=UTC)
    session.add(Run(trigger="scheduled", status="ok", started_at=t0, finished_at=t0 + timedelta(minutes=10)))
    await session.commit()
    await login(client, make_user, status="approved")
    r = await client.get("/api/me")
    assert r.status_code == 200
    body = r.json()
    assert set(body) == {
        "id", "email", "is_admin", "status", "residence_country", "timezone",
        "min_yoe", "focus", "citizenships", "next_run_at", "last_updated_at", "pending_approvals",
    }  # fmt: skip
    assert body["email"] == "u@example.com" and body["citizenships"] == []
    assert body["focus"] == "both"  # new users look for both until they choose
    assert body["next_run_at"].startswith("2026-12-22T09:00:00")
    assert body["last_updated_at"].startswith("2026-12-20T09:10:00")
    assert body["pending_approvals"] is None  # only admins get the count


async def test_me_pending_approvals_for_admin(client, make_user):
    await make_user(email="p1@example.com", status="pending")
    await make_user(email="p2@example.com", status="pending")
    await make_user(email="ok@example.com", status="approved")
    await login(client, make_user, email="admin@example.com", status="approved", is_admin=True)
    assert (await client.get("/api/me")).json()["pending_approvals"] == 2


async def test_me_requires_auth(client):
    assert (await client.get("/api/me")).status_code == 401


async def test_profile_roundtrip_dedupes_and_replaces(client, make_user):
    await login(client, make_user)
    body = {"residence_country": "de", "timezone": "Europe/Berlin", "citizenships": ["pk", "PK", "de"]}
    assert (await client.put("/api/me/profile", json=body)).status_code == 200
    me = (await client.get("/api/me")).json()
    assert me["residence_country"] == "DE" and me["timezone"] == "Europe/Berlin"
    assert sorted(me["citizenships"]) == ["DE", "PK"]
    await client.put("/api/me/profile", json={**body, "citizenships": ["PK"]})
    assert (await client.get("/api/me")).json()["citizenships"] == ["PK"]


async def test_profile_rejects_bad_country_422(client, make_user):
    await login(client, make_user)
    ok = {"residence_country": "DE", "timezone": "Europe/Berlin", "citizenships": []}
    assert (await client.put("/api/me/profile", json={**ok, "residence_country": "ZZ"})).status_code == 422
    assert (await client.put("/api/me/profile", json={**ok, "citizenships": ["XX"]})).status_code == 422


async def test_profile_rejects_bad_timezone_422(client, make_user):
    await login(client, make_user)
    body = {"residence_country": "DE", "timezone": "Mars/Base", "citizenships": []}
    assert (await client.put("/api/me/profile", json=body)).status_code == 422


async def test_min_yoe(client, make_user):
    await login(client, make_user)
    assert (await client.put("/api/me/min-yoe", json={"min_yoe": 3})).status_code == 200
    assert (await client.get("/api/me")).json()["min_yoe"] == 3
    assert (await client.put("/api/me/min-yoe", json={"min_yoe": None})).status_code == 200
    assert (await client.get("/api/me")).json()["min_yoe"] is None
    assert (await client.put("/api/me/min-yoe", json={"min_yoe": 41})).status_code == 422
    assert (await client.put("/api/me/min-yoe", json={"min_yoe": -1})).status_code == 422


async def test_focus_roundtrip(client, make_user):
    await login(client, make_user)
    r = await client.put("/api/me/focus", json={"focus": "remote"})
    assert r.status_code == 200 and r.json()["focus"] == "remote"  # answers with the updated /api/me
    assert (await client.get("/api/me")).json()["focus"] == "remote"
    assert (await client.put("/api/me/focus", json={"focus": "relocation"})).json()["focus"] == "relocation"
    assert (await client.put("/api/me/focus", json={"focus": "both"})).json()["focus"] == "both"


async def test_focus_rejects_unknown_values_422(client, make_user):
    await login(client, make_user)
    for body in ({"focus": "abroad"}, {"focus": "Remote"}, {"focus": None}, {}):
        assert (await client.put("/api/me/focus", json=body)).status_code == 422
    assert (await client.get("/api/me")).json()["focus"] == "both"


async def test_focus_requires_auth(client):
    assert (await client.put("/api/me/focus", json={"focus": "remote"})).status_code == 401


async def test_locations_crud(client, make_user):
    await login(client, make_user)
    r = await client.post("/api/me/locations", json={"country": "de", "city": "  Berlin "})
    assert r.status_code == 201
    assert r.json() == {"id": r.json()["id"], "country": "DE", "city": "Berlin"}
    r2 = await client.post("/api/me/locations", json={"country": "NL", "city": "  "})
    assert r2.json()["city"] is None
    assert len((await client.get("/api/me/locations")).json()) == 2
    assert (await client.post("/api/me/locations", json={"country": "ZZ"})).status_code == 422
    assert (await client.delete(f"/api/me/locations/{r.json()['id']}")).status_code == 204
    assert len((await client.get("/api/me/locations")).json()) == 1


async def test_location_duplicate_409(client, make_user):
    await login(client, make_user)
    assert (await client.post("/api/me/locations", json={"country": "DE", "city": "Berlin"})).status_code == 201
    assert (await client.post("/api/me/locations", json={"country": "DE", "city": "Berlin"})).status_code == 409
    assert (await client.post("/api/me/locations", json={"country": "DE"})).status_code == 201
    assert (await client.post("/api/me/locations", json={"country": "DE", "city": None})).status_code == 409


async def test_location_limit_422(client, make_user, session):
    u = await login(client, make_user)
    session.add_all([SearchLocation(user_id=u.id, country="DE", city=f"c{i}") for i in range(20)])
    await session.commit()
    assert (await client.post("/api/me/locations", json={"country": "NL"})).status_code == 422


async def test_add_title_stores_builtin_chips_but_hides_them(client, make_user, session):
    await login(client, make_user)
    r = await client.post("/api/me/titles", json={"title": "  Software Engineer "})
    assert r.status_code == 201
    assert set(r.json()) == {"id", "title"}
    assert r.json()["title"] == "Software Engineer"
    listed = (await client.get("/api/me/titles")).json()
    assert [set(t) for t in listed] == [{"id", "title"}]
    chips = (await session.execute(select(TitleChip))).scalars().all()
    assert len(chips) >= 1 and all(c.origin == "builtin" for c in chips)
    assert chips[0].chip == "Software Engineer"
    assert chips[0].chip_normalized == "engineer software"


async def test_title_validation_and_duplicates(client, make_user):
    await login(client, make_user)
    assert (await client.post("/api/me/titles", json={"title": "   "})).status_code == 422
    assert (await client.post("/api/me/titles", json={"title": "x" * 121})).status_code == 422
    assert (await client.post("/api/me/titles", json={"title": "Data Engineer"})).status_code == 201
    assert (await client.post("/api/me/titles", json={"title": " data engineer "})).status_code == 409


async def test_title_limit_422(client, make_user, session):
    u = await login(client, make_user)
    session.add_all([SearchTitle(user_id=u.id, title=f"t{i}") for i in range(20)])
    await session.commit()
    assert (await client.post("/api/me/titles", json={"title": "one more"})).status_code == 422


async def test_delete_title_cascades_chips(client, make_user, session):
    await login(client, make_user)
    tid = (await client.post("/api/me/titles", json={"title": "Software Engineer"})).json()["id"]
    assert (await client.delete(f"/api/me/titles/{tid}")).status_code == 204
    assert (await session.execute(select(func.count()).select_from(TitleChip))).scalar_one() == 0
    assert (await client.delete(f"/api/me/titles/{tid}")).status_code == 404


async def test_pending_user_can_edit_settings(client, make_user):
    await login(client, make_user, status="pending")
    assert (await client.put("/api/me/min-yoe", json={"min_yoe": 2})).status_code == 200
    assert (await client.post("/api/me/titles", json={"title": "Backend Engineer"})).status_code == 201


async def test_rejected_user_forbidden(client, make_user):
    await login(client, make_user, status="rejected")
    assert (await client.get("/api/me")).status_code == 403


async def test_cannot_delete_other_users_location_404(client, make_user, session):
    other = await make_user(email="o@example.com")
    loc = SearchLocation(user_id=other.id, country="DE", city=None)
    title = SearchTitle(user_id=other.id, title="Theirs")
    session.add_all([loc, title])
    await session.commit()
    await login(client, make_user)
    assert (await client.delete(f"/api/me/locations/{loc.id}")).status_code == 404
    assert (await client.delete(f"/api/me/titles/{title.id}")).status_code == 404
    assert (await session.execute(select(func.count()).select_from(UserCitizenship))).scalar_one() == 0


async def test_countries_list_sorted_and_auth(client, make_user):
    assert (await client.get("/api/countries")).status_code == 401
    await login(client, make_user)
    r = await client.get("/api/countries")
    assert r.status_code == 200
    body = r.json()
    assert {"code": "DE", "name": "Germany"} in body
    assert all(set(c) == {"code", "name"} for c in body)
    names = [c["name"] for c in body]
    assert names == sorted(names, key=geo.fold)
