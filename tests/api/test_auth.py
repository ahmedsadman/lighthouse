from datetime import timedelta

import pytest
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


@pytest.mark.parametrize("status", ["suspended", "rejected"])
async def test_blocked_user_403_says_which(client, make_user, status):
    """The app's blocked screen tells a suspended account from a rejected registration."""
    await make_user(status=status)
    await client.post("/api/auth/login", json=CREDS)
    res = await client.get("/_test/active")
    assert res.json() == {"detail": f"Account {status}"}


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


async def test_password_hashing_runs_in_threadpool(client, make_user, monkeypatch):
    from lighthouse.api import auth_routes

    called = []
    real = auth_routes.run_in_threadpool

    async def spy(fn, *args, **kwargs):
        called.append(fn.__name__)
        return await real(fn, *args, **kwargs)

    monkeypatch.setattr(auth_routes, "run_in_threadpool", spy)
    assert (await client.post("/api/auth/register", json=CREDS)).status_code == 201
    assert (await client.post("/api/auth/login", json=CREDS)).status_code == 200
    assert called == ["hash_password", "verify_password"]


@pytest.mark.parametrize(
    "path, body",
    [
        ("/api/auth/login", {"email": "nobody@example.com", "password": "password123"}),
        ("/api/auth/register", {"email": "nope", "password": "password123"}),
    ],
)
async def test_auth_endpoints_rate_limited_per_ip(app, path, body, fixed_now):
    from httpx import ASGITransport, AsyncClient

    async with AsyncClient(transport=ASGITransport(app=app, client=("203.0.113.7", 1)), base_url="http://t") as c:
        codes = [(await c.post(path, json=body)).status_code for _ in range(11)]
        assert codes[:10] == [codes[0]] * 10 and codes[0] in (401, 422)
        assert codes[10] == 429
        r = await c.post(path, json=body)
        assert r.status_code == 429 and int(r.headers["retry-after"]) > 0
    # another client IP (as set by the proxy-aware server) has its own budget
    async with AsyncClient(transport=ASGITransport(app=app, client=("198.51.100.2", 1)), base_url="http://t") as c:
        assert (await c.post(path, json=body)).status_code != 429
    fixed_now.advance(minutes=5, seconds=1)
    async with AsyncClient(transport=ASGITransport(app=app, client=("203.0.113.7", 1)), base_url="http://t") as c:
        assert (await c.post(path, json=body)).status_code != 429


def test_rate_limiter_window(fixed_now):
    from lighthouse.auth.ratelimit import RateLimiter

    limiter = RateLimiter(2, timedelta(minutes=5))
    assert limiter.hit("a") is None and limiter.hit("a") is None
    retry = limiter.hit("a")
    assert retry is not None and 0 < retry <= 300
    assert limiter.hit("b") is None
    fixed_now.advance(minutes=5, seconds=1)
    assert limiter.hit("a") is None


async def test_rate_limit_keys_on_cf_connecting_ip(app, fixed_now):
    from httpx import ASGITransport, AsyncClient

    app.state.settings.trust_cf_connecting_ip = True
    body = {"email": "nobody@example.com", "password": "password123"}
    async with AsyncClient(transport=ASGITransport(app=app, client=("10.0.0.5", 1)), base_url="http://t") as c:
        first = {"CF-Connecting-IP": "198.51.100.1"}
        for _ in range(10):
            assert (await c.post("/api/auth/login", json=body, headers=first)).status_code != 429
        assert (await c.post("/api/auth/login", json=body, headers=first)).status_code == 429
        other = {"CF-Connecting-IP": "198.51.100.2"}
        assert (await c.post("/api/auth/login", json=body, headers=other)).status_code != 429


async def test_cf_header_ignored_when_not_trusted(app, fixed_now):
    from httpx import ASGITransport, AsyncClient

    assert app.state.settings.trust_cf_connecting_ip is False
    body = {"email": "nobody@example.com", "password": "password123"}
    async with AsyncClient(transport=ASGITransport(app=app, client=("10.0.0.5", 1)), base_url="http://t") as c:
        for i in range(10):
            headers = {"CF-Connecting-IP": f"198.51.100.{i}"}
            assert (await c.post("/api/auth/login", json=body, headers=headers)).status_code != 429
        headers = {"CF-Connecting-IP": "198.51.100.99"}
        assert (await c.post("/api/auth/login", json=body, headers=headers)).status_code == 429


def test_empty_cf_header_falls_back_to_peer():
    from types import SimpleNamespace

    from starlette.requests import Request

    from lighthouse.auth.ratelimit import client_ip

    def make(header: str | None, client: tuple[str, int] | None, trust: bool = True) -> Request:
        headers = [(b"cf-connecting-ip", header.encode())] if header is not None else []
        app = SimpleNamespace(state=SimpleNamespace(settings=SimpleNamespace(trust_cf_connecting_ip=trust)))
        return Request({"type": "http", "headers": headers, "client": client, "app": app})

    assert client_ip(make("", ("10.0.0.5", 1234))) == "10.0.0.5"
    assert client_ip(make(" 203.0.113.9 ", ("10.0.0.5", 1234))) == "203.0.113.9"
    assert client_ip(make(" 203.0.113.9 ", ("10.0.0.5", 1234), trust=False)) == "10.0.0.5"
    assert client_ip(make(None, None)) == "unknown"
