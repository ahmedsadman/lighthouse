import socket
from datetime import datetime, timedelta, timezone

import pytest
import pytest_asyncio

from lighthouse import clock
from lighthouse.config import Settings
from lighthouse.db import Base, make_engine, make_session_factory
import lighthouse.models  # noqa: F401  (register tables)

START = datetime(2026, 12, 28, 9, 0, tzinfo=timezone.utc)


_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", None}


@pytest.fixture(autouse=True)
def _isolated_settings(monkeypatch):
    """Tests never read the developer's `.env` (it may hold a real API key) nor inherit its variables."""
    monkeypatch.setitem(Settings.model_config, "env_file", None)
    for name in Settings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    """Fail fast on any real outbound connection (HTTP mocks and in-process ASGI transports are unaffected)."""
    real_getaddrinfo, real_connect = socket.getaddrinfo, socket.socket.connect

    def getaddrinfo(host, *args, **kwargs):
        if host not in _LOCAL_HOSTS:
            raise OSError(f"network disabled in tests: {host}")
        return real_getaddrinfo(host, *args, **kwargs)

    def connect(sock, address):
        if sock.family in (socket.AF_INET, socket.AF_INET6) and address[0] not in _LOCAL_HOSTS:
            raise OSError(f"network disabled in tests: {address}")
        return real_connect(sock, address)

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    monkeypatch.setattr(socket.socket, "connect", connect)


@pytest.fixture(autouse=True)
def _no_http_waits(monkeypatch):
    """Source HTTP pacing and 429 backoff never really sleep in tests (tests that check waits inject a fake)."""
    from lighthouse.sources import http

    async def no_wait(seconds: float) -> None:
        return None

    monkeypatch.setattr(http, "default_sleep", no_wait)


class FixedNow:
    """Mutable clock. Call `advance(minutes=..., hours=..., days=...)` to move time forward."""

    def __init__(self, start: datetime):
        self.now = start

    def advance(self, **kwargs) -> datetime:
        self.now += timedelta(**kwargs)
        return self.now

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def fixed_now(monkeypatch) -> FixedNow:
    holder = FixedNow(START)
    monkeypatch.setattr(clock, "utcnow", holder)
    return holder


@pytest_asyncio.fixture
async def engine(tmp_path):
    eng = make_engine(f"sqlite+aiosqlite:///{tmp_path / 'test.db'}")
    async with eng.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield eng
    await eng.dispose()


@pytest_asyncio.fixture
async def session(engine):
    async with make_session_factory(engine)() as s:
        yield s
