import pytest_asyncio
from fastapi import Depends
from httpx import ASGITransport, AsyncClient

from lighthouse.api.app import create_app
from lighthouse.auth.deps import require_active, require_admin
from lighthouse.auth.passwords import hash_password
from lighthouse.config import Settings
from lighthouse.db import make_session_factory
from lighthouse.models import User


@pytest_asyncio.fixture
async def settings():
    return Settings(openrouter_api_key="k", secret_key="s", session_idle_minutes=30)


@pytest_asyncio.fixture
async def app(engine, settings, tmp_path):
    app = create_app(settings, make_session_factory(engine), frontend_dist=tmp_path / "nope")

    @app.get("/_test/active")
    async def active(user: User = Depends(require_active)):
        return {"email": user.email}

    @app.get("/_test/admin")
    async def admin(user: User = Depends(require_admin)):
        return {"email": user.email}

    return app


@pytest_asyncio.fixture
async def client(app):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


@pytest_asyncio.fixture
async def make_user(session):
    async def _make(email="u@example.com", password="password123", **kwargs) -> User:
        u = User(email=email, password_hash=hash_password(password), **kwargs)
        session.add(u)
        await session.commit()
        return u

    return _make
