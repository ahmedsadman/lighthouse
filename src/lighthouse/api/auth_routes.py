from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from lighthouse.api.schemas import LoginIn, RegisterIn, StatusOut
from lighthouse.auth import sessions
from lighthouse.auth.deps import COOKIE_NAME, get_db
from lighthouse.auth.passwords import hash_password, verify_password
from lighthouse.models import User

router = APIRouter(prefix="/api")

# Verified against when the email is unknown, so timing does not reveal which emails exist.
_DUMMY_HASH = hash_password("lighthouse-dummy-password")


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


@router.post("/auth/register", status_code=201, response_model=StatusOut)
async def register(body: RegisterIn, db: AsyncSession = Depends(get_db)):
    exists = (await db.execute(select(User.id).where(User.email == body.email))).first()
    if exists:
        raise HTTPException(status_code=409, detail="Email already registered")
    db.add(User(email=body.email, password_hash=hash_password(body.password)))
    try:
        await db.commit()
    except IntegrityError:
        raise HTTPException(status_code=409, detail="Email already registered")
    return StatusOut(status="pending")


@router.post("/auth/login")
async def login(body: LoginIn, request: Request, response: Response, db: AsyncSession = Depends(get_db)):
    user = (await db.execute(select(User).where(User.email == body.email))).scalar_one_or_none()
    ok = verify_password(body.password, user.password_hash if user else _DUMMY_HASH)
    if user is None or not ok:
        raise HTTPException(status_code=401, detail="Invalid email or password")
    token = await sessions.create_session(db, user.id, _idle(request))
    _set_session_cookie(response, request, token)
    return {"status": user.status}


@router.post("/auth/logout", status_code=204)
async def logout(request: Request, db: AsyncSession = Depends(get_db)):
    token = request.cookies.get(COOKIE_NAME)
    if token:
        await sessions.delete_session(db, token)
    response = Response(status_code=204)
    response.delete_cookie(
        COOKIE_NAME, path="/", httponly=True, samesite="lax", secure=request.url.scheme == "https"
    )
    return response


@router.post("/session/extend", status_code=204)
async def extend(request: Request, db: AsyncSession = Depends(get_db)):
    token = request.cookies.get(COOKIE_NAME)
    if not token or not await sessions.extend_session(db, token, _idle(request)):
        raise HTTPException(status_code=401, detail="Not authenticated")
    response = Response(status_code=204)
    _set_session_cookie(response, request, token)
    return response
