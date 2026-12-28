from collections.abc import Iterable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from lighthouse.models import AtsBoard

SUPPORTED_ATS = ("greenhouse", "ashby", "lever")


def _clean(row: dict) -> tuple[str, str, str] | None:
    ats = str(row.get("ats") or "").strip().lower()
    slug = str(row.get("slug") or "").strip()
    if ats not in SUPPORTED_ATS or not slug:
        return None
    host = str(row.get("host") or "global").strip().lower()
    return ats, slug, host if host in ("global", "eu") else "global"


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
    ats, slug = ats.strip().lower(), slug.strip()
    if ats not in SUPPORTED_ATS or not slug:
        raise ValueError(f"ats must be one of {SUPPORTED_ATS} and slug non-empty")
    board = (await db.execute(select(AtsBoard).where(AtsBoard.ats == ats, AtsBoard.slug == slug))).scalar_one_or_none()
    if board is None:
        db.add(AtsBoard(ats=ats, slug=slug, origin="manual"))
    else:
        board.origin = "manual"
        board.active = True
    await db.commit()
