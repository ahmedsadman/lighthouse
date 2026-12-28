from datetime import datetime, timedelta, timezone

import pytest
import pytest_asyncio

from lighthouse import clock
from lighthouse.db import Base, make_engine, make_session_factory
import lighthouse.models  # noqa: F401  (register tables)

START = datetime(2026, 12, 28, 9, 0, tzinfo=timezone.utc)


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
