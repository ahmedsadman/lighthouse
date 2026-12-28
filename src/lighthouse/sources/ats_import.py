import csv
import io
from collections.abc import Iterable

from sqlalchemy import insert, select
from sqlalchemy.ext.asyncio import AsyncSession

from lighthouse.models import AtsBoard

SUPPORTED_ATS = ("greenhouse", "ashby", "lever")


async def existing_board_keys(db: AsyncSession) -> set[tuple[str, str]]:
    """(ats, lowercased slug) of every board row, active or not."""
    return {(ats, slug.lower()) for ats, slug in await db.execute(select(AtsBoard.ats, AtsBoard.slug))}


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


def parse_boards_csv(text: str) -> list[dict]:
    """Rows of a boards CSV (columns: ats, slug, optional host, ...). Raises ValueError when it is not one."""
    reader = csv.DictReader(io.StringIO(text))
    try:
        if not {"ats", "slug"} <= set(reader.fieldnames or ()):
            raise ValueError("not a boards CSV (needs ats and slug columns)")
        return list(reader)
    except csv.Error as exc:
        raise ValueError(f"unparseable CSV: {exc}") from exc


async def import_ats(db: AsyncSession, rows: Iterable[dict]) -> int:
    """Upsert dataset boards (greenhouse/ashby/lever only). Returns the number of new boards.

    Existing rows are left untouched: `manual` and `discovered` rows are never modified or deleted, and a
    deactivated board is never reactivated. Slugs are matched case-insensitively (discovery stores them lowercased).
    """
    existing = await existing_board_keys(db)
    new: list[dict] = []
    for row in rows:
        cleaned = _clean(row)
        if cleaned is None:
            continue
        ats, slug, host = cleaned
        if (ats, slug.lower()) in existing:
            continue
        new.append({"ats": ats, "slug": slug, "host": host, "origin": "dataset"})
        existing.add((ats, slug.lower()))
    if new:
        await db.execute(insert(AtsBoard), new)  # one executemany: the full dataset is ~30k rows
    await db.commit()
    return len(new)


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
