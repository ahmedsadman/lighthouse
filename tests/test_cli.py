import asyncio

from sqlalchemy import select

from lighthouse import cli
from lighthouse.auth.passwords import verify_password
from lighthouse.db import make_session_factory
from lighthouse.models import User


async def _users(engine):
    async with make_session_factory(engine)() as s:
        return list((await s.execute(select(User))).scalars())




async def test_cli_create_admin_is_approved_admin(engine):
    await cli.run(["create-admin", "Admin@Example.com", "--password", "password123"], engine)
    (u,) = await _users(engine)
    assert u.email == "admin@example.com"
    assert u.is_admin is True
    assert u.status == "approved"
    assert u.approved_at is not None
    assert verify_password("password123", u.password_hash)


async def test_cli_reset_password(engine):
    await cli.run(["create-admin", "a@example.com", "--password", "password123"], engine)
    await cli.run(["reset-password", "A@example.com", "--password", "newpassword1"], engine)
    (u,) = await _users(engine)
    assert verify_password("newpassword1", u.password_hash)


async def test_cli_reset_password_unknown_user_errors(engine):
    import pytest

    with pytest.raises(SystemExit):
        await cli.run(["reset-password", "x@example.com", "--password", "newpassword1"], engine)


async def test_cli_short_password_errors(engine):
    import pytest

    with pytest.raises(SystemExit):
        await cli.run(["create-admin", "a@example.com", "--password", "short"], engine)
    assert await _users(engine) == []
