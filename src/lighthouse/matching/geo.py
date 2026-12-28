"""Geo reference data: country names/aliases, region tags, timezone offsets."""

import json
import re
import unicodedata
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

REGIONS = (
    "europe",
    "eu",
    "eea",
    "schengen",
    "emea",
    "americas",
    "north_america",
    "latin_america",
    "apac",
    "asia",
    "middle_east",
    "africa",
    "oceania",
)

_DATA = Path(__file__).parent / "data" / "countries.json"


def fold(text: str) -> str:
    """Lowercase and strip accents, for case/accent-insensitive comparison."""
    decomposed = unicodedata.normalize("NFKD", text)
    stripped = "".join(c for c in decomposed if not unicodedata.combining(c))
    return stripped.casefold().strip()


@lru_cache(maxsize=1)
def _countries() -> dict[str, dict]:
    return json.loads(_DATA.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def _name_index() -> dict[str, str]:
    index: dict[str, str] = {}
    for code, entry in _countries().items():
        for name in (entry["name"], *entry["aliases"]):
            index.setdefault(fold(name), code)
    return index


def regions_of(country: str) -> frozenset[str]:
    entry = _countries().get((country or "").upper())
    return frozenset(entry["regions"]) if entry else frozenset()


def country_names(country: str) -> list[str]:
    entry = _countries().get((country or "").upper())
    return [entry["name"], *entry["aliases"]] if entry else []


def find_country(name: str) -> str | None:
    """ISO-2 code for a country name or alias (case/accent-insensitive)."""
    return _name_index().get(fold(name or ""))


def name_pattern(names: list[str]) -> re.Pattern[str] | None:
    """Whole-word, case/accent-insensitive pattern for already-folded matching."""
    folded = sorted({fold(n) for n in names if n and n.strip()}, key=len, reverse=True)
    if not folded:
        return None
    alternation = "|".join(re.escape(n) for n in folded)
    return re.compile(rf"(?<!\w)(?:{alternation})(?!\w)")


def utc_offset_hours(tz: str | None, at: datetime) -> float | None:
    if not tz:
        return None
    try:
        offset = at.astimezone(ZoneInfo(tz)).utcoffset()
    except (ValueError, OSError, KeyError):  # ZoneInfoNotFoundError is a KeyError
        return None
    return offset.total_seconds() / 3600 if offset is not None else None


def is_country(code: str) -> bool:
    return (code or "").upper() in _countries()


def country_list() -> list[dict[str, str]]:
    """All known countries as [{code, name}], sorted by name."""
    items = [{"code": code, "name": entry["name"]} for code, entry in _countries().items()]
    return sorted(items, key=lambda c: fold(c["name"]))
