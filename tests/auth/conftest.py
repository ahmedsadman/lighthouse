import pytest_asyncio

from lighthouse.models import User


@pytest_asyncio.fixture
async def user(session):
    u = User(email="a@example.com", password_hash="x")
    session.add(u)
    await session.commit()
    return u
