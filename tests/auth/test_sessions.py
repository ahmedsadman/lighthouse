from datetime import timedelta
from hashlib import sha256

from lighthouse.auth.sessions import (
    create_session,
    delete_session,
    extend_session,
    get_session_user,
)
from lighthouse.models import Session, User

IDLE = timedelta(minutes=30)


async def test_token_not_stored_raw(session, user, fixed_now):
    tok = await create_session(session, user.id, IDLE)
    assert (await session.get(Session, tok)) is None
    row = await session.get(Session, sha256(tok.encode()).hexdigest())
    assert row is not None
    assert row.expires_at == fixed_now.now + IDLE


async def test_get_session_user(session, user, fixed_now):
    tok = await create_session(session, user.id, IDLE)
    got = await get_session_user(session, tok)
    assert got is not None and got.id == user.id
    assert await get_session_user(session, "nope") is None


async def test_expired_session_returns_none(session, user, fixed_now):
    tok = await create_session(session, user.id, IDLE)
    fixed_now.advance(minutes=31)
    assert await get_session_user(session, tok) is None


async def test_extend_throttled(session, user, fixed_now):
    t0 = fixed_now.now
    uid = user.id
    tok = await create_session(session, uid, IDLE)
    key = sha256(tok.encode()).hexdigest()
    fixed_now.advance(minutes=1)
    assert await extend_session(session, tok, IDLE)
    session.expire_all()
    assert (await session.get(Session, key)).expires_at == t0 + IDLE
    fixed_now.advance(minutes=6)
    assert await extend_session(session, tok, IDLE)
    session.expire_all()
    assert (await session.get(Session, key)).expires_at == t0 + timedelta(minutes=7) + IDLE
    assert (await session.get(User, uid)).last_active_at == t0 + timedelta(minutes=7)


async def test_extend_after_expiry_false(session, user, fixed_now):
    tok = await create_session(session, user.id, IDLE)
    fixed_now.advance(minutes=31)
    assert not await extend_session(session, tok, IDLE)
    assert not await extend_session(session, "missing", IDLE)


async def test_delete_session(session, user, fixed_now):
    tok = await create_session(session, user.id, IDLE)
    await delete_session(session, tok)
    assert await get_session_user(session, tok) is None
    await delete_session(session, tok)  # idempotent
