from datetime import timedelta
from functools import cache

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from lighthouse import clock
from lighthouse.api.schemas import LoginIn, RegisterIn, StatusOut
from lighthouse.auth import sessions
from lighthouse.auth.deps import COOKIE_NAME, get_db
from lighthouse.auth.passwords import hash_password, verify_password
from lighthouse.auth.ratelimit import limit_auth
from lighthouse.models import User

router = APIRouter(prefix="/api")


@cache
def _dummy_hash() -> str:
    """Verified against when the email is unknown, so timing does not reveal which emails exist. Computed on
    first use (argon2 is slow), from a worker thread."""
    return hash_password("lighthouse-dummy-password")


def _idle(request: Request) -> timedelta:
    return timedelta(minutes=request.app.state.settings.session_idle_minutes)


def _set_session_cookie(response: Response, request: Request, token: str) -> None:
    response.set_cookie(
        COOKIE_NAME,
        token,
        max_age=int(_idle(request).total_seconds()),
        httponly=True,
        samesite="lax",
        secure=request.url.scheme == "https",
        path="/",
    )


@router.post("/auth/register", status_code=201, response_model=StatusOut, dependencies=[Depends(limit_auth)])
async def register(body: RegisterIn, db: AsyncSession = Depends(get_db)):
    exists = (await db.execute(select(User.id).where(User.email == body.email))).first()
    if exists:
        raise HTTPException(status_code=409, detail="Email already registered")
    # argon2 is deliberately slow: keep it off the event loop
    db.add(User(email=body.email, password_hash=await run_in_threadpool(hash_password, body.password)))
    try:
        await db.commit()
    except IntegrityError as err:
        raise HTTPException(status_code=409, detail="Email already registered") from err
    return StatusOut(status="pending")


@router.post("/auth/login", dependencies=[Depends(limit_auth)])
async def login(body: LoginIn, request: Request, response: Response, db: AsyncSession = Depends(get_db)):
    user = (await db.execute(select(User).where(User.email == body.email))).scalar_one_or_none()
    stored = user.password_hash if user else await run_in_threadpool(_dummy_hash)
    ok = await run_in_threadpool(verify_password, body.password, stored)
    if user is None or not ok:
        raise HTTPException(status_code=401, detail="Invalid email or password")
    user.last_active_at = clock.utcnow()  # committed with the new session ("Online now" right after login)
    token = await sessions.create_session(db, user.id, _idle(request))
    _set_session_cookie(response, request, token)
    return {"status": user.status}


@router.post("/auth/logout", status_code=204)
async def logout(request: Request, db: AsyncSession = Depends(get_db)):
    token = request.cookies.get(COOKIE_NAME)
    if token:
        await sessions.delete_session(db, token)
    response = Response(status_code=204)
    response.delete_cookie(COOKIE_NAME, path="/", httponly=True, samesite="lax", secure=request.url.scheme == "https")
    return response


@router.post("/session/extend", status_code=204)
async def extend(request: Request, db: AsyncSession = Depends(get_db)):
    token = request.cookies.get(COOKIE_NAME)
    if not token or not await sessions.extend_session(db, token, _idle(request)):
        raise HTTPException(status_code=401, detail="Not authenticated")
    response = Response(status_code=204)
    _set_session_cookie(response, request, token)
    return response
