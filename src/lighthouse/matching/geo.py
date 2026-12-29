"""Geo reference data: country names/aliases, region tags, timezone offsets, cities and subdivisions."""

import gzip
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


def fold_words(text: str) -> str:
    """`fold`, then runs of non-word characters collapsed to one space ("St. Louis" -> "st louis")."""
    return " ".join(re.sub(r"[^\w]+", " ", fold(text)).split())


def _city_key(name: str) -> str:
    key = fold_words(name)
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


_CITIES = Path(__file__).parent / "data" / "cities.tsv.gz"
_SUBDIVISIONS = Path(__file__).parent / "data" / "subdivisions.json"
_MAX_CITY_WORDS = 4
# A subdivision or country code counts only uppercase and right after a comma in the original text (", CA",
# ", NSW", ", FR").
_SUBDIVISION_CODE = re.compile(r",\s*([A-Z]{2,3})(?!\w)")


@lru_cache(maxsize=1)
def _city_index() -> dict[str, frozenset[str]]:
    """Folded city name -> countries (GeoNames cities15000, built by scripts/build_cities.py). Loaded on first
    use; each distinct country set is one shared frozenset."""
    shared: dict[str, frozenset[str]] = {}
    index: dict[str, frozenset[str]] = {}
    with gzip.open(_CITIES, "rt", encoding="utf-8") as f:
        for line in f:
            key, _, ccs = line.rstrip("\n").partition("\t")
            value = shared.get(ccs)
            if value is None:
                value = shared[ccs] = frozenset(ccs.split(","))
            index[key] = value
    return index


@lru_cache(maxsize=1)
def _subdivisions() -> tuple[re.Pattern[str], dict[str, frozenset[str]], dict[str, frozenset[str]]]:
    """(full-name pattern, folded full name -> countries, code -> countries). A full name that is also a
    country name ("Georgia") counts as that country too; so does a code that is an ISO country code ("DE")."""
    names: dict[str, set[str]] = {}
    codes: dict[str, set[str]] = {}
    for country, entries in json.loads(_SUBDIVISIONS.read_text(encoding="utf-8")).items():
        for code, full_names in entries.items():
            codes.setdefault(code, {country}).add(country)
            for name in full_names:
                names.setdefault(fold(name), {country}).add(country)
    for name, ccs in names.items():
        if (also := find_country(name)) is not None:
            ccs.add(also)
    for code, ccs in codes.items():
        if is_country(code):
            ccs.add(code)
    return (
        name_pattern(list(names)),
        {k: frozenset(v) for k, v in names.items()},
        {k: frozenset(v) for k, v in codes.items()},
    )


def _code_countries(code: str) -> frozenset[str]:
    """Countries of an uppercase code found after a comma: a subdivision code (with the ISO country of the same
    code, if any) or else an ISO 3166-1 alpha-2 country code ("Paris, FR")."""
    found = _subdivisions()[2].get(code)
    if found is None and len(code) == 2 and is_country(code):
        found = frozenset({code})
    return found or frozenset()


def _subdivision_hints(text: str) -> tuple[set[str], str]:
    """Countries hinted by subdivision names and by subdivision/country codes after a comma, and the text with
    the matched codes blanked out."""
    name_re, names, _ = _subdivisions()
    hints = {cc for m in name_re.finditer(fold(text)) for cc in names[m.group(0)]}
    matches = ((m.span(1), _code_countries(m.group(1))) for m in _SUBDIVISION_CODE.finditer(text))
    found = [(span, ccs) for span, ccs in matches if ccs]
    for (start, end), ccs in reversed(found):
        hints |= ccs
        text = text[:start] + " " + text[end:]
    return hints, text


def _city_countries(text: str) -> set[str]:
    """Union of the countries of every city named: word n-grams up to 4 long, longest first, non-overlapping."""
    index = _city_index()
    words = fold_words(text).split()
    found: set[str] = set()
    i = 0
    while i < len(words):
        for n in range(min(_MAX_CITY_WORDS, len(words) - i), 0, -1):
            ccs = index.get(" ".join(words[i : i + n]))
            if ccs is not None:
                found |= ccs
                i += n
                break
        else:
            i += 1
    return found


@lru_cache(maxsize=65536)
def location_countries(text: str | None) -> frozenset[str]:
    """ISO-2 codes a free-text job location points to; empty when unknown.

    Country names win. Otherwise subdivision hints H (US states, Canadian provinces, Australian states, and
    ISO country codes after a comma) and city countries C: C & H when both are found (C | H if they don't overlap), else whichever was found.
    An ambiguous city counts as all its countries ("London" -> {GB, CA}).
    """
    if not text or not text.strip():
        return frozenset()
    if countries := countries_in(text):
        return countries
    hints, rest = _subdivision_hints(text)
    cities = _city_countries(rest)
    if hints and cities:
        return frozenset(cities & hints or cities | hints)
    return frozenset(hints or cities)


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
