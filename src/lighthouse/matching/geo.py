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
    return _name_pattern(tuple(names))


@lru_cache(maxsize=4096)
def _name_pattern(names: tuple[str, ...]) -> re.Pattern[str] | None:
    folded = sorted({fold(n) for n in names if n and n.strip()}, key=len, reverse=True)
    if not folded:
        return None
    alternation = "|".join(re.escape(n) for n in folded)
    return re.compile(rf"(?<!\w)(?:{alternation})(?!\w)")


# Names that also denote places inside other countries (US states, "Latin America"): never used to reject.
_AMBIGUOUS_NAMES = frozenset({"georgia", "jersey", "america"})
# Sub-national places containing a country name, masked before looking for countries.
_MASKED_PLACES = re.compile(r"(?<!\w)(?:new mexico|new south wales|jersey city|new jersey)(?!\w)")
# All-caps short aliases (US, UK, USA, UAE, ...) are matched case-sensitively so "us" the pronoun never counts.
_CODE_ALIAS = re.compile(r"^[A-Z]{2,3}$")


@lru_cache(maxsize=1)
def _country_patterns() -> tuple[re.Pattern[str], dict[str, str], re.Pattern[str], dict[str, str]]:
    folded: dict[str, str] = {}
    codes: dict[str, str] = {}
    for code, entry in _countries().items():
        for name in (entry["name"], *entry["aliases"]):
            if _CODE_ALIAS.match(name):
                codes.setdefault(name, code)
            elif fold(name) not in _AMBIGUOUS_NAMES:
                folded.setdefault(fold(name), code)
    name_re = name_pattern(list(folded))
    code_re = re.compile(rf"(?<![\w.])(?:{'|'.join(sorted(codes, key=len, reverse=True))})(?![\w])")
    return name_re, folded, code_re, codes


@lru_cache(maxsize=65536)
def countries_in(text: str | None) -> frozenset[str]:
    """ISO-2 codes of the countries a free-text location names (whole words; ambiguous names ignored)."""
    if not text or not text.strip():
        return frozenset()
    name_re, folded, code_re, codes = _country_patterns()
    found = {folded[m.group(0)] for m in name_re.finditer(_MASKED_PLACES.sub(" ", fold(text)))}
    found |= {codes[m.group(0)] for m in code_re.finditer(text)}
    return frozenset(found)


# Local and English names of cities, folded; each group is one city. Users and the LLM may use either.
_CITY_GROUPS = (
    ("munich", "munchen", "muenchen"),
    ("cologne", "koln", "koeln"),
    ("vienna", "wien"),
    ("zurich", "zuerich"),
    ("lisbon", "lisboa"),
    ("prague", "praha"),
    ("warsaw", "warszawa"),
    ("rome", "roma"),
    ("milan", "milano"),
    ("florence", "firenze"),
    ("the hague", "den haag"),
    ("brussels", "bruxelles", "brussel"),
    ("gothenburg", "goteborg"),
    ("copenhagen", "kobenhavn", "københavn"),
    ("naples", "napoli"),
    ("geneva", "geneve"),
)
_CITY_CANON = {name: group[0] for group in _CITY_GROUPS for name in group}


def _city_key(name: str) -> str:
    key = " ".join(re.sub(r"[^\w]+", " ", fold(name)).split())
    return _CITY_CANON.get(key, key)


def city_variants(city: str) -> list[str]:
    """The folded city name plus its known local/English names."""
    key = _city_key(city)
    group = next((g for g in _CITY_GROUPS if g[0] == key), ())
    return list(dict.fromkeys([fold(city), key, *group]))


def same_city(a: str, b: str) -> bool:
    """Loose city comparison: exonyms unified, then either name's words contained in the other's
    ("Frankfurt" ~ "Frankfurt am Main")."""
    ka, kb = _city_key(a), _city_key(b)
    if not ka or not kb:
        return False
    if ka == kb:
        return True
    ta, tb = set(ka.split()), set(kb.split())
    return ta <= tb or tb <= ta


def utc_offset_hours(tz: str | None, at: datetime) -> float | None:
    if not tz:
        return None
    try:
        offset = at.astimezone(ZoneInfo(tz)).utcoffset()
    except (ValueError, OSError, KeyError):  # ZoneInfoNotFoundError is a KeyError
        return None
    return offset.total_seconds() / 3600 if offset is not None else None


def norm_country(code: str | None) -> str:
    """A country code as stored: trimmed and uppercase ("" for None)."""
    return (code or "").strip().upper()


def is_country(code: str) -> bool:
    return (code or "").upper() in _countries()


def country_list() -> list[dict[str, str]]:
    """All known countries as [{code, name}], sorted by name."""
    items = [{"code": code, "name": entry["name"]} for code, entry in _countries().items()]
    return sorted(items, key=lambda c: fold(c["name"]))
