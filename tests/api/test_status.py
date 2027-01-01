from unittest.mock import AsyncMock, MagicMock

from httpx import ASGITransport, AsyncClient
from sqlalchemy.exc import OperationalError

from lighthouse.api.app import create_app
from lighthouse.db import make_engine, make_session_factory


async def test_status_ok_without_login(client):
    r = await client.get("/status")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}
    assert "set-cookie" not in r.headers


async def test_status_503_when_the_database_fails(settings, tmp_path):
    session = MagicMock()
    session.execute = AsyncMock(side_effect=OperationalError("SELECT 1", {}, Exception("db down")))
    session.__aenter__ = AsyncMock(return_value=session)
    session.__aexit__ = AsyncMock(return_value=False)
    app = create_app(settings, MagicMock(return_value=session), frontend_dist=tmp_path / "nope")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        r = await c.get("/status")
    assert r.status_code == 503
    assert r.json() == {"status": "unavailable"}


async def test_status_503_with_a_real_failing_engine(settings, tmp_path):
    engine = make_engine(f"sqlite+aiosqlite:///{tmp_path}/missing-dir/x.db")
    app = create_app(settings, make_session_factory(engine), frontend_dist=tmp_path / "nope")
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
            r = await c.get("/status")
    finally:
        await engine.dispose()
    assert r.status_code == 503
    assert r.json() == {"status": "unavailable"}
