from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from lighthouse import scheduling
from lighthouse.api.schemas import (
    FocusIn,
    LocationIn,
    LocationOut,
    MeOut,
    MinYoeIn,
    ProfileIn,
    TitleIn,
    TitleOut,
)
from lighthouse.auth.deps import get_db, require_active
from lighthouse.matching import geo
from lighthouse.matching.normalize import builtin_chips, chip_key
from lighthouse.models import SearchLocation, SearchTitle, TitleChip, User, UserCitizenship

router = APIRouter(prefix="/api/me", dependencies=[Depends(require_active)])

countries_router = APIRouter(prefix="/api/countries", dependencies=[Depends(require_active)])

MAX_LOCATIONS = 20
MAX_TITLES = 20


@countries_router.get("")
async def list_countries() -> list[dict[str, str]]:
    return geo.country_list()


async def _me(db: AsyncSession, request: Request, user: User) -> MeOut:
    countries = (
        (await db.execute(select(UserCitizenship.country).where(UserCitizenship.user_id == user.id)))
        .scalars()
        .all()
    )
    interval = timedelta(hours=request.app.state.settings.poll_interval_hours)
    pending = None
    if user.is_admin:
        stmt = select(func.count()).select_from(User).where(User.status == "pending")
        pending = (await db.execute(stmt)).scalar_one()
    return MeOut(
        id=user.id,
        email=user.email,
        is_admin=user.is_admin,
        status=user.status,
        residence_country=user.residence_country,
        timezone=user.timezone,
        min_yoe=user.min_yoe,
        focus=user.focus,
        citizenships=sorted(countries),
        next_run_at=await scheduling.next_run_at(db, interval),
        last_updated_at=await scheduling.last_finished_at(db),
        pending_approvals=pending,
    )


@router.get("", response_model=MeOut)
async def get_me(request: Request, user: User = Depends(require_active), db: AsyncSession = Depends(get_db)):
    return await _me(db, request, user)


@router.put("/profile", response_model=MeOut)
async def put_profile(
    body: ProfileIn, request: Request, user: User = Depends(require_active), db: AsyncSession = Depends(get_db)
):
    user.residence_country = body.residence_country
    user.timezone = body.timezone
    await db.execute(delete(UserCitizenship).where(UserCitizenship.user_id == user.id))
    db.add_all(UserCitizenship(user_id=user.id, country=c) for c in sorted(set(body.citizenships)))
    await db.commit()
    return await _me(db, request, user)


@router.put("/min-yoe", response_model=MeOut)
async def put_min_yoe(
    body: MinYoeIn, request: Request, user: User = Depends(require_active), db: AsyncSession = Depends(get_db)
):
    user.min_yoe = body.min_yoe
    await db.commit()
    return await _me(db, request, user)


@router.put("/focus", response_model=MeOut)
async def put_focus(
    body: FocusIn, request: Request, user: User = Depends(require_active), db: AsyncSession = Depends(get_db)
):
    """The Jobs page's default kind filter. Matching ignores it, so it applies at once (not from the next run)."""
    user.focus = body.focus
    await db.commit()
    return await _me(db, request, user)


@router.get("/locations", response_model=list[LocationOut])
async def list_locations(user: User = Depends(require_active), db: AsyncSession = Depends(get_db)):
    stmt = select(SearchLocation).where(SearchLocation.user_id == user.id).order_by(SearchLocation.id)
    return (await db.execute(stmt)).scalars().all()


@router.post("/locations", status_code=201, response_model=LocationOut)
async def add_location(body: LocationIn, user: User = Depends(require_active), db: AsyncSession = Depends(get_db)):
    count = (
        await db.execute(select(func.count()).select_from(SearchLocation).where(SearchLocation.user_id == user.id))
    ).scalar_one()
    if count >= MAX_LOCATIONS:
        raise HTTPException(status_code=422, detail=f"At most {MAX_LOCATIONS} locations")
    loc = SearchLocation(user_id=user.id, country=body.country, city=body.city or None)
    db.add(loc)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(status_code=409, detail="Location already added") from None
    return loc


@router.delete("/locations/{location_id}", status_code=204)
async def delete_location(location_id: int, user: User = Depends(require_active), db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        delete(SearchLocation).where(SearchLocation.id == location_id, SearchLocation.user_id == user.id)
    )
    if result.rowcount == 0:
        raise HTTPException(status_code=404, detail="Location not found")
    await db.commit()
    return Response(status_code=204)


@router.get("/titles", response_model=list[TitleOut])
async def list_titles(user: User = Depends(require_active), db: AsyncSession = Depends(get_db)):
    stmt = select(SearchTitle).where(SearchTitle.user_id == user.id).order_by(SearchTitle.id)
    return (await db.execute(stmt)).scalars().all()


@router.post("/titles", status_code=201, response_model=TitleOut)
async def add_title(body: TitleIn, user: User = Depends(require_active), db: AsyncSession = Depends(get_db)):
    existing = (await db.execute(select(SearchTitle.title).where(SearchTitle.user_id == user.id))).scalars().all()
    if len(existing) >= MAX_TITLES:
        raise HTTPException(status_code=422, detail=f"At most {MAX_TITLES} titles")
    if body.title.casefold() in {t.casefold() for t in existing}:
        raise HTTPException(status_code=409, detail="Title already added")
    title = SearchTitle(user_id=user.id, title=body.title)
    db.add(title)
    await db.flush()
    seen: set[str] = set()
    for phrase in builtin_chips(body.title):
        key = chip_key(phrase)
        if key and key not in seen:
            seen.add(key)
            db.add(TitleChip(title_id=title.id, chip=phrase, chip_normalized=key, origin="builtin"))
    await db.commit()
    return title


@router.delete("/titles/{title_id}", status_code=204)
async def delete_title(title_id: int, user: User = Depends(require_active), db: AsyncSession = Depends(get_db)):
    title = (
        await db.execute(select(SearchTitle).where(SearchTitle.id == title_id, SearchTitle.user_id == user.id))
    ).scalar_one_or_none()
    if title is None:
        raise HTTPException(status_code=404, detail="Title not found")
    await db.delete(title)
    await db.commit()
    return Response(status_code=204)
