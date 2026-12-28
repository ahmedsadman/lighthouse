import secrets
from datetime import timedelta
from hashlib import sha256

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from lighthouse import clock
from lighthouse.models import Session, User


def _key(token: str) -> str:
    return sha256(token.encode()).hexdigest()


async def create_session(db: AsyncSession, user_id: int, idle: timedelta) -> str:
    """Create a session; returns the raw token (only its SHA-256 is stored)."""
    token = secrets.token_urlsafe(32)
    now = clock.utcnow()
    db.add(Session(id=_key(token), user_id=user_id, created_at=now, expires_at=now + idle))
    await db.commit()
    return token


async def get_session_user(db: AsyncSession, token: str) -> User | None:
    row = (
        await db.execute(
            select(User)
            .join(Session, Session.user_id == User.id)
            .where(Session.id == _key(token), Session.expires_at > clock.utcnow())
        )
    ).scalar_one_or_none()
    return row


async def extend_session(
    db: AsyncSession, token: str, idle: timedelta, min_step: timedelta = timedelta(minutes=5)
) -> bool:
    """Slide the expiry forward. Returns False if missing/expired.

    Writes only when the expiry would move by more than `min_step`.
    """
    now = clock.utcnow()
    sess = (await db.execute(select(Session).where(Session.id == _key(token)))).scalar_one_or_none()
    if sess is None or sess.expires_at <= now:
        return False
    new_expiry = now + idle
    if new_expiry - sess.expires_at > min_step:
        sess.expires_at = new_expiry
        await db.execute(update(User).where(User.id == sess.user_id).values(last_active_at=now))
        await db.commit()
    return True


async def delete_session(db: AsyncSession, token: str) -> None:
    await db.execute(delete(Session).where(Session.id == _key(token)))
    await db.commit()
