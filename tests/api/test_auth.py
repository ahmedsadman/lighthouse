from sqlalchemy import select

from lighthouse.models import Session, User

CREDS = {"email": "u@example.com", "password": "password123"}


async def test_register_creates_pending_user(client, session):
    r = await client.post("/api/auth/register", json={"email": "  U@Example.com ", "password": "password123"})
    assert r.status_code == 201
    assert r.json() == {"status": "pending"}
    user = (await session.execute(select(User))).scalar_one()
    assert user.email == "u@example.com"
    assert user.status == "pending"
    assert user.is_admin is False
    assert user.password_hash != "password123"


async def test_register_duplicate_409(client):
    assert (await client.post("/api/auth/register", json=CREDS)).status_code == 201
    r = await client.post("/api/auth/register", json={**CREDS, "email": "U@EXAMPLE.com"})
    assert r.status_code == 409


async def test_short_password_422(client):
    r = await client.post("/api/auth/register", json={"email": "u@example.com", "password": "short"})
    assert r.status_code == 422


async def test_bad_email_422(client):
    r = await client.post("/api/auth/register", json={"email": "nope", "password": "password123"})
    assert r.status_code == 422


async def test_login_sets_httponly_cookie(client, make_user):
    await make_user()
    r = await client.post("/api/auth/login", json=CREDS)
    assert r.status_code == 200
    cookie = r.headers["set-cookie"].lower()
    assert "lh_session=" in cookie
    assert "httponly" in cookie
    assert "samesite=lax" in cookie
    assert "secure" not in cookie
    assert (await client.get("/_test/active")).status_code == 200


async def test_login_cookie_secure_on_https(app, make_user):
    from httpx import ASGITransport, AsyncClient

    await make_user()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as c:
        r = await c.post("/api/auth/login", json=CREDS)
    assert "secure" in r.headers["set-cookie"].lower()


async def test_login_wrong_password_401(client, make_user):
    await make_user()
    r = await client.post("/api/auth/login", json={**CREDS, "password": "wrongpass1"})
    assert r.status_code == 401
    assert "set-cookie" not in r.headers
    r = await client.post("/api/auth/login", json={"email": "nobody@example.com", "password": "password123"})
    assert r.status_code == 401


async def test_pending_user_can_login(client, make_user):
    await make_user()  # default status pending
    assert (await client.post("/api/auth/login", json=CREDS)).status_code == 200


async def test_extend_204_then_401_after_expiry(client, make_user, fixed_now):
    await make_user()
    await client.post("/api/auth/login", json=CREDS)
    fixed_now.advance(minutes=20)
    assert (await client.post("/api/session/extend")).status_code == 204
    fixed_now.advance(minutes=29)  # still alive thanks to the extension
    assert (await client.post("/api/session/extend")).status_code == 204
    fixed_now.advance(minutes=31)
    assert (await client.post("/api/session/extend")).status_code == 401


async def test_extend_without_cookie_401(client):
    assert (await client.post("/api/session/extend")).status_code == 401


async def test_logout_invalidates_cookie(client, make_user, session):
    await make_user()
    await client.post("/api/auth/login", json=CREDS)
    assert (await client.post("/api/auth/logout")).status_code == 204
    assert (await client.post("/api/session/extend")).status_code == 401
    assert (await session.execute(select(Session))).first() is None


async def test_logout_without_cookie_204(client):
    assert (await client.post("/api/auth/logout")).status_code == 204


async def test_active_route_requires_login(client):
    assert (await client.get("/_test/active")).status_code == 401


async def test_suspended_user_403_on_active_routes(client, make_user):
    await make_user(status="suspended")
    assert (await client.post("/api/auth/login", json=CREDS)).status_code == 200
    assert (await client.get("/_test/active")).status_code == 403


async def test_rejected_user_403_on_active_routes(client, make_user):
    await make_user(status="rejected")
    await client.post("/api/auth/login", json=CREDS)
    assert (await client.get("/_test/active")).status_code == 403


async def test_non_admin_403_on_admin_dep(client, make_user):
    await make_user(status="approved")
    await client.post("/api/auth/login", json=CREDS)
    assert (await client.get("/_test/admin")).status_code == 403


async def test_admin_passes_admin_dep(client, make_user):
    await make_user(status="approved", is_admin=True)
    await client.post("/api/auth/login", json=CREDS)
    assert (await client.get("/_test/admin")).status_code == 200


async def test_extend_resets_cookie_lifetime(client, make_user):
    await make_user()
    await client.post("/api/auth/login", json=CREDS)
    r = await client.post("/api/session/extend")
    cookie = r.headers["set-cookie"].lower()
    assert "lh_session=" in cookie
    assert "max-age=1800" in cookie
    assert "httponly" in cookie
    assert "samesite=lax" in cookie
