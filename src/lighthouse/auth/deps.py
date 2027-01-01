from collections.abc import AsyncIterator
from typing import Any, TypeVar

from fastapi import Depends, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from lighthouse.auth import sessions
from lighthouse.models import User

COOKIE_NAME = "lh_session"

M = TypeVar("M")


async def get_db(request: Request) -> AsyncIterator[AsyncSession]:
    async with request.app.state.session_factory() as db:
        yield db


async def get_or_404(db: AsyncSession, model: type[M], pk: Any, detail: str) -> M:
    """`db.get(model, pk)`, raising 404 with `detail` when the row does not exist."""
    obj = await db.get(model, pk)
    if obj is None:
        raise HTTPException(status_code=404, detail=detail)
    return obj


async def current_user(request: Request, db: AsyncSession = Depends(get_db)) -> User:
    token = request.cookies.get(COOKIE_NAME)
    user = await sessions.get_session_user(db, token) if token else None
    if user is None:
        raise HTTPException(status_code=401, detail="Not authenticated")
    return user


async def require_active(user: User = Depends(current_user)) -> User:
    if user.status in ("rejected", "suspended"):
        # the app's blocked screen reads which one from the detail
        raise HTTPException(status_code=403, detail=f"Account {user.status}")
    return user


async def require_admin(user: User = Depends(require_active)) -> User:
    if not user.is_admin:
        raise HTTPException(status_code=403, detail="Admin only")
    return user
