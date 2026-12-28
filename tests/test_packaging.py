from httpx import ASGITransport, AsyncClient

from lighthouse.api.app import app_from_env
from lighthouse.config import get_settings


async def test_app_from_env_serves_index_and_api(tmp_path, monkeypatch):
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<html><body>lighthouse</body></html>")
    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    monkeypatch.setenv("SECRET_KEY", "s")
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path}/app.db")
    monkeypatch.setenv("LIGHTHOUSE_FRONTEND_DIST", str(dist))
    get_settings.cache_clear()
    try:
        app = app_from_env()
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client:
            index = await client.get("/")
            assert index.status_code == 200
            assert "text/html" in index.headers["content-type"]
            assert (await client.get("/api/me")).status_code == 401
    finally:
        get_settings.cache_clear()
