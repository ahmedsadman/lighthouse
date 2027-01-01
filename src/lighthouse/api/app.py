import os
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse

from lighthouse.api import admin_routes, auth_routes, jobs_routes, settings_routes, status_routes
from lighthouse.auth.ratelimit import AUTH_MAX_REQUESTS, AUTH_WINDOW, RateLimiter
from lighthouse.config import Settings, get_settings
from lighthouse.db import make_engine, make_session_factory

FRONTEND_DIST = Path(__file__).resolve().parents[3] / "frontend" / "dist"


def create_app(settings: Settings, session_factory, frontend_dist: Path = FRONTEND_DIST) -> FastAPI:
    app = FastAPI(title="Lighthouse")
    app.state.settings = settings
    app.state.session_factory = session_factory
    app.state.auth_limiter = RateLimiter(AUTH_MAX_REQUESTS, AUTH_WINDOW)
    app.include_router(auth_routes.router)
    app.include_router(settings_routes.router)
    app.include_router(settings_routes.countries_router)
    app.include_router(jobs_routes.router)
    app.include_router(admin_routes.router)
    app.include_router(status_routes.router)

    if frontend_dist.is_dir():
        root = frontend_dist.resolve()

        @app.get("/{path:path}", include_in_schema=False)
        async def spa(path: str):
            if path == "api" or path.startswith("api/"):
                raise HTTPException(status_code=404)
            candidate = (root / path).resolve()
            if path and candidate.is_file() and candidate.is_relative_to(root):
                return FileResponse(candidate)
            return FileResponse(root / "index.html")

    return app


def app_from_env() -> FastAPI:
    """Uvicorn factory (`--factory`): settings from the environment, frontend dir from LIGHTHOUSE_FRONTEND_DIST."""
    settings = get_settings()
    session_factory = make_session_factory(make_engine(settings.database_url))
    dist = Path(os.environ.get("LIGHTHOUSE_FRONTEND_DIST", FRONTEND_DIST))
    return create_app(settings, session_factory, frontend_dist=dist)
