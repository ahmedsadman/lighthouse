"""Upkeep of the company-board list (Greenhouse/Ashby/Lever slugs).

- `refresh_dataset`: at the start of a run, download the open boards dataset when it was never imported or the
  last check is older than the refresh interval, and merge it (`import_ats`: new boards only).
- `discover` / `add_discovered`: board links found in jobs from the other sources become `discovered` boards.
- `board_stats`: list health for the admin page.
"""

import hashlib
import logging
import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta

import httpx
from sqlalchemy import case, func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from lighthouse.models import BOARD_ORIGINS, AppState, AtsBoard
from lighthouse.sources.ats_import import existing_board_keys, import_ats, parse_boards_csv
from lighthouse.sources.http import make_client

log = logging.getLogger(__name__)

KEY_CHECKED = "ats_dataset_checked_at"
KEY_CHANGED = "ats_dataset_changed_at"
KEY_HASH = "ats_dataset_hash"
STALE_AFTER = timedelta(days=90)


# ─── app_state ──────────────────────────────────────────────────────────


async def get_state(db: AsyncSession, *keys: str) -> dict[str, str]:
    rows = await db.execute(select(AppState.key, AppState.value).where(AppState.key.in_(keys)))
    return dict(rows.all())


async def set_state(db: AsyncSession, values: dict[str, str], now: datetime) -> None:
    """Upsert keys (does not commit)."""
    for key, value in values.items():
        row = await db.get(AppState, key)
        if row is None:
            db.add(AppState(key=key, value=value, updated_at=now))
        else:
            row.value, row.updated_at = value, now


def _parse_time(value: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(value) if value else None
    except ValueError:
        return None


# ─── Dataset import ─────────────────────────────────────────────────────


@dataclass(frozen=True)
class DatasetImport:
    rows: int
    added: int
    changed: bool  # content hash differs from the last import


async def apply_dataset(db: AsyncSession, data: bytes, now: datetime) -> DatasetImport:
    """Merge a downloaded boards CSV and record its check time, hash and (if the hash differs) change time.

    Raises ValueError when the content is not a boards CSV; nothing is written then.
    """
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError(f"cannot decode the dataset as UTF-8: {exc}") from exc
    rows = parse_boards_csv(text)
    digest = hashlib.sha256(data).hexdigest()
    changed = (await get_state(db, KEY_HASH)).get(KEY_HASH) != digest
    values = {KEY_CHECKED: now.isoformat()}
    if changed:
        values |= {KEY_HASH: digest, KEY_CHANGED: now.isoformat()}
    await set_state(db, values, now)
    added = await import_ats(db, rows)  # commits the state together with the new boards
    return DatasetImport(rows=len(rows), added=added, changed=changed)


async def _is_fresh(db: AsyncSession, refresh_days: int, now: datetime) -> bool:
    has_dataset = (await db.execute(select(AtsBoard.id).where(AtsBoard.origin == "dataset").limit(1))).first()
    checked = _parse_time((await get_state(db, KEY_CHECKED)).get(KEY_CHECKED))
    return has_dataset is not None and checked is not None and now - checked < timedelta(days=refresh_days)


async def refresh_dataset(db: AsyncSession, url: str, refresh_days: int, now: datetime) -> dict:
    """Download and merge the dataset when due. Returns the run's `details.boards` dataset fields.

    A failed download (network, non-200, unparseable) or a database error while merging is logged and reported,
    never raised; the list is kept (a failed merge is rolled back; a rollback that fails too is only logged).
    """
    url = url.strip()
    if not url:
        return {"dataset": "disabled"}
    if await _is_fresh(db, refresh_days, now):
        return {"dataset": "skipped (fresh)"}
    try:
        async with make_client() as http:
            resp = await http.get(url)
        if resp.status_code != 200:
            raise ValueError(f"HTTP {resp.status_code}")
        result = await apply_dataset(db, resp.content, now)
    except SQLAlchemyError as exc:
        try:
            await db.rollback()
        except Exception as rollback_exc:  # the original error is what gets reported; never raise from here
            log.warning("ATS dataset import: rollback failed: %s: %s", type(rollback_exc).__name__, rollback_exc)
        error = f"{type(exc).__name__}: {exc}"
        log.warning("ATS dataset import from %s failed: %s; keeping the current board list", url, error)
        return {"dataset": "error", "dataset_error": error[:500]}
    except (httpx.HTTPError, ValueError) as exc:
        error = f"{type(exc).__name__}: {exc}" if isinstance(exc, httpx.HTTPError) else str(exc)
        log.warning("ATS dataset download from %s failed: %s; keeping the current board list", url, error)
        return {"dataset": "error", "dataset_error": error[:500]}
    log.info(
        "ATS dataset: %d rows, %d new boards, %s",
        result.rows,
        result.added,
        "changed" if result.changed else "unchanged",
    )
    if not result.changed and not result.added:
        return {"dataset": "unchanged"}
    return {"dataset": f"imported {result.added} new"}


# ─── Discovery ──────────────────────────────────────────────────────────

_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,99}$", re.IGNORECASE)
_CASE_SENSITIVE = frozenset({"lever"})  # Lever slugs are fetched as written; Greenhouse/Ashby ignore case
# Capture everything slug-like (including characters that make a slug invalid, like '%'), then validate, so an
# encoded or unusual path is rejected instead of being truncated to a different company's slug.
_SLUG = r"([\w.%~+-]+)"
_HOST = r"(?<![\w.-])"  # the host starts here (not 'notjobs.lever.co')
_PATTERNS: tuple[tuple[str, str, re.Pattern], ...] = tuple(
    (ats, host, re.compile(pattern, re.IGNORECASE))
    for ats, host, pattern in (
        ("greenhouse", "global", _HOST + r"(?:boards|job-boards)\.greenhouse\.io/" + _SLUG),
        ("greenhouse", "global", _HOST + r"boards-api\.greenhouse\.io/v1/boards/" + _SLUG),
        ("greenhouse", "global", r"(?<![\w-])greenhouse\.io/embed/[\w-]+\?(?:[^\s\"'<>#]*?&)?for=" + _SLUG),
        ("ashby", "global", _HOST + r"jobs\.ashbyhq\.com/" + _SLUG),
        ("lever", "global", _HOST + r"jobs\.lever\.co/" + _SLUG),
        ("lever", "eu", _HOST + r"jobs\.eu\.lever\.co/" + _SLUG),
    )
)
_MARKERS = ("greenhouse.io", "ashbyhq.com", "lever.co")
_NOT_SLUGS = frozenset({"embed"})  # path segments that are not company slugs


def discover(text: str) -> set[tuple[str, str, str]]:
    """(ats, slug, host) of the company-board links in `text`, validated. Greenhouse and Ashby slugs are
    lowercased; Lever slugs keep the case seen in the link (the first spelling wins when several differ only by
    case)."""
    lowered = text.lower()
    if not any(marker in lowered for marker in _MARKERS):
        return set()
    found: dict[tuple[str, str], tuple[str, str, str]] = {}
    for ats, host, pattern in _PATTERNS:
        for match in pattern.finditer(text):
            slug = match.group(1).rstrip(".")
            if ats not in _CASE_SENSITIVE:
                slug = slug.lower()
            if slug.lower() not in _NOT_SLUGS and _SLUG_RE.match(slug):
                found.setdefault((ats, slug.lower()), (ats, slug, host))
    return set(found.values())


async def add_discovered(db: AsyncSession, found: Iterable[tuple[str, str, str]]) -> int:
    """Insert boards not in the list yet (any origin, active or not; slugs compared case-insensitively) as
    `discovered`. Returns how many."""
    found = sorted(set(found))
    if not found:
        return 0
    existing = await existing_board_keys(db)
    added = 0
    for ats, slug, host in found:
        if (ats, slug.lower()) not in existing:
            db.add(AtsBoard(ats=ats, slug=slug, host=host, origin="discovered"))
            existing.add((ats, slug.lower()))
            added += 1
    await db.commit()
    return added


# ─── Stats ──────────────────────────────────────────────────────────────


async def board_stats(db: AsyncSession, now: datetime, dataset_url: str) -> dict:
    """Board counts and dataset freshness. `dataset_stale`: no observed change for more than STALE_AFTER, or
    never imported while a dataset URL is set."""
    by_origin = dict.fromkeys(BOARD_ORIGINS, 0)
    active = 0
    for origin, total, n_active in await db.execute(
        select(AtsBoard.origin, func.count(), func.sum(case((AtsBoard.active.is_(True), 1), else_=0))).group_by(
            AtsBoard.origin
        )
    ):
        by_origin[origin] = total
        active += n_active or 0
    state = await get_state(db, KEY_CHECKED, KEY_CHANGED)
    checked, changed = _parse_time(state.get(KEY_CHECKED)), _parse_time(state.get(KEY_CHANGED))
    stale = now - changed > STALE_AFTER if changed is not None else bool(dataset_url.strip())
    return {
        "active": active,
        "total": sum(by_origin.values()),
        "by_origin": by_origin,
        "dataset_checked_at": checked,
        "dataset_changed_at": changed,
        "dataset_stale": stale,
    }
