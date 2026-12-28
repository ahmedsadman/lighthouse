from collections.abc import Iterable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from lighthouse.models import AtsBoard

SUPPORTED_ATS = ("greenhouse", "ashby", "lever")


def _board_key(ats: str, slug: str) -> tuple[str, str] | None:
    """Normalized (ats, slug), or None when the ATS is unsupported or the slug empty."""
    ats, slug = ats.strip().lower(), slug.strip()
    return (ats, slug) if ats in SUPPORTED_ATS and slug else None


def _clean(row: dict) -> tuple[str, str, str] | None:
    key = _board_key(str(row.get("ats") or ""), str(row.get("slug") or ""))
    if key is None:
        return None
    host = str(row.get("host") or "global").strip().lower()
    return *key, host if host in ("global", "eu") else "global"


async def import_ats(db: AsyncSession, rows: Iterable[dict]) -> int:
    """Upsert dataset boards (greenhouse/ashby/lever only). Returns the number of new boards.

    Existing rows are left untouched; in particular `origin="manual"` rows are never modified or deleted.
    """
    existing = {(b.ats, b.slug) for b in (await db.execute(select(AtsBoard))).scalars()}
    added = 0
    for row in rows:
        cleaned = _clean(row)
        if cleaned is None or cleaned[:2] in existing:
            continue
        ats, slug, host = cleaned
        db.add(AtsBoard(ats=ats, slug=slug, host=host, origin="dataset"))
        existing.add((ats, slug))
        added += 1
    await db.commit()
    return added


async def add_manual_board(db: AsyncSession, ats: str, slug: str) -> None:
    """Add (or promote an existing dataset row to) a manual board and make sure it is active."""
    key = _board_key(ats, slug)
    if key is None:
        raise ValueError(f"ats must be one of {SUPPORTED_ATS} and slug non-empty")
    ats, slug = key
    board = (await db.execute(select(AtsBoard).where(AtsBoard.ats == ats, AtsBoard.slug == slug))).scalar_one_or_none()
    if board is None:
        db.add(AtsBoard(ats=ats, slug=slug, origin="manual"))
    else:
        board.origin = "manual"
        board.active = True
    await db.commit()
