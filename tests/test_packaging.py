import gzip
import json
from importlib.resources import files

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


async def test_status_is_not_shadowed_by_the_spa(tmp_path, monkeypatch):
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
            r = await client.get("/status")
            assert r.status_code == 200
            assert r.json() == {"status": "ok"}
            assert r.headers["content-type"] == "application/json"
    finally:
        get_settings.cache_clear()


def test_geo_data_files_ship_inside_the_package():
    # uv_build packs everything under src/lighthouse into the wheel and the image copies src/, so data files
    # must live inside the package and be readable through importlib.resources.
    data = files("lighthouse.matching") / "data"
    assert "DE" in json.loads((data / "countries.json").read_text(encoding="utf-8"))
    assert {"US", "CA", "AU"} <= set(json.loads((data / "subdivisions.json").read_text(encoding="utf-8")))
    lines = gzip.decompress((data / "cities.tsv.gz").read_bytes()).decode("utf-8").splitlines()
    assert len(lines) > 100_000
    assert "berlin\tDE\tDE" in lines  # name, countries, countries where it is a major city
