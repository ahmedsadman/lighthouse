from unittest.mock import AsyncMock, MagicMock

from httpx import ASGITransport, AsyncClient
from sqlalchemy.exc import OperationalError

from lighthouse.api.app import create_app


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
