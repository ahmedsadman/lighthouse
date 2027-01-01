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
    if text.isascii():  # same result, much faster on long English text
        return text.casefold().strip()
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


def _trie(names) -> str:
    """Regex alternation of the names as a character trie: same matches as a longest-first alternation (greedy,
    backtracking to shorter names), but each position tries one branch per character instead of every name, which
    matters on long texts."""
    root: dict = {}
    for name in names:
        node = root
        for ch in name:
            node = node.setdefault(ch, {})
        node[""] = {}

    def emit(node: dict) -> str:
        branches = [re.escape(ch) + emit(child) for ch, child in sorted(node.items()) if ch]
        if not branches:
            return ""
        body = branches[0] if len(branches) == 1 else f"(?:{'|'.join(branches)})"
        return f"(?:{body})?" if "" in node else body

    return emit(root)


# Names that also denote places inside other countries (US states, "Latin America"): never used to reject.
_AMBIGUOUS_NAMES = frozenset({"georgia", "jersey", "america"})
# Sub-national places containing a country name, masked before looking for countries.
_MASKED_PLACES = re.compile(
    r"(?<!\w)(?:new mexico|new south wales|jersey city|new jersey|new england|port of spain)(?!\w)"
)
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
    name_re = re.compile(rf"(?<!\w)(?:{_trie(folded)})(?!\w)")
    code_re = re.compile(rf"(?<![\w.])(?:{'|'.join(sorted(codes, key=len, reverse=True))})(?![\w])")
    return name_re, folded, code_re, codes


@lru_cache(maxsize=65536)
def countries_in(text: str | None) -> frozenset[str]:
    """ISO-2 codes of the countries a free-text location names (whole words; ambiguous names ignored)."""
    return countries_named(text)


def countries_named(text: str | None, folded: str | None = None) -> frozenset[str]:
    """`countries_in` without the cache, for long texts such as descriptions; `folded` is `fold(text)` when the
    caller already has it."""
    if not text or not text.strip():
        return frozenset()
    name_re, names, code_re, codes = _country_patterns()
    folded = fold(text) if folded is None else folded
    found = {names[m.group(0)] for m in name_re.finditer(_MASKED_PLACES.sub(" ", folded))}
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
def _city_data() -> tuple[dict[str, frozenset[str]], dict[str, frozenset[str]]]:
    """(folded city name -> countries, folded name -> countries where it names a major city: population
    >= 500,000 or a national capital). GeoNames cities15000, built by scripts/build_cities.py; loaded on first
    use; each distinct country set is one shared frozenset."""
    shared: dict[str, frozenset[str]] = {}
    index: dict[str, frozenset[str]] = {}
    major: dict[str, frozenset[str]] = {}

    def one(ccs: str) -> frozenset[str]:
        value = shared.get(ccs)
        if value is None:
            value = shared[ccs] = frozenset(ccs.split(","))
        return value

    with gzip.open(_CITIES, "rt", encoding="utf-8") as f:
        for line in f:
            key, ccs, majors = line.rstrip("\n").split("\t")
            index[key] = one(ccs)
            if majors:
                major[key] = one(majors)
    return index, major


def _city_index() -> dict[str, frozenset[str]]:
    return _city_data()[0]


def _major_index() -> dict[str, frozenset[str]]:
    return _city_data()[1]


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


def _subdivision_hints(text: str) -> tuple[set[str], set[str], str]:
    """Countries hinted by subdivision names, countries hinted by subdivision/country codes after a comma, and the
    text with the matched codes blanked out."""
    name_re, names, _ = _subdivisions()
    name_hints = {cc for m in name_re.finditer(fold(text)) for cc in names[m.group(0)]}
    code_hints: set[str] = set()
    matches = ((m.span(1), _code_countries(m.group(1))) for m in _SUBDIVISION_CODE.finditer(text))
    found = [(span, ccs) for span, ccs in matches if ccs]
    for (start, end), ccs in reversed(found):
        code_hints |= ccs
        text = text[:start] + " " + text[end:]
    return name_hints, code_hints, text


def _city_countries(text: str) -> tuple[set[str], set[str]]:
    """Countries of every city named, and of the major cities among them: word n-grams up to 4 long, longest
    first, non-overlapping."""
    index, major = _city_data()
    words = fold_words(text).split()
    found: set[str] = set()
    found_major: set[str] = set()
    i = 0
    while i < len(words):
        for n in range(min(_MAX_CITY_WORDS, len(words) - i), 0, -1):
            key = " ".join(words[i : i + n])
            ccs = index.get(key)
            if ccs is not None:
                found |= ccs
                found_major |= major.get(key, frozenset())
                i += n
                break
        else:
            i += 1
    return found, found_major


_WORD = re.compile(r"\w+")


def major_city_countries(text: str | None) -> frozenset[str]:
    """Countries of the major cities a long text (a description) names; uncached. Same longest-first n-gram scan
    as for locations, but a name starts only at a capitalised word ("London", not "london") and counts only when
    it is a major city's name, so small towns named like words ("Reading", "Bath") never count."""
    if not text:
        return frozenset()
    index, major = _city_data()
    words = _WORD.findall(text)
    folded: dict[int, str] = {}

    def word(j: int) -> str:
        w = folded.get(j)
        if w is None:
            w = folded[j] = fold(words[j])
        return w

    found: set[str] = set()
    i, total = 0, len(words)
    while i < total:
        if not words[i][0].isupper():
            i += 1
            continue
        for n in range(min(_MAX_CITY_WORDS, total - i), 0, -1):
            key = " ".join(word(j) for j in range(i, i + n))
            if key in index:
                found |= major.get(key, frozenset())
                i += n
                break
        else:
            i += 1
    return frozenset(found)


# Segment separators of a multi-location string ("San Francisco, CA; London, UK", "Remote, US/CA").
_SEGMENT_SEP = re.compile(r"[;|/\n&]|\s(?:and|or)\s", re.IGNORECASE)
# Words of a segment that names no place ("Remote", "Hybrid", "On-site"): such a segment is skipped.
_WORKPLACE_WORDS = frozenset(
    {
        "remote",
        "hybrid",
        "onsite",
        "on",
        "site",
        "office",
        "in",
        "person",
        "home",
        "based",
        "work",
        "from",
        "wfh",
        "fully",
        "first",
        "friendly",
        "flexible",
        "only",
        "telecommute",
        "virtual",
        "100",
        "hq",
        "headquarters",
        "the",
    }
)
_BARE_CODE = re.compile(r"^\W*([A-Z]{2,3})\W*$")
_AND_MARK = "\x00"  # stands for "and" inside a protected country name while splitting


@lru_cache(maxsize=1)
def _and_names() -> list[tuple[re.Pattern[str], str]]:
    """(pattern, canonical name) for country names containing "and", so "Trinidad & Tobago" or "St. Kitts and
    Nevis" are never split into segments; the canonical name has the "and" marked."""
    found = []
    for code, entry in _countries().items():
        for name in (entry["name"], *entry["aliases"]):
            parts = re.split(r"\s+and\s+", name)
            if len(parts) < 2:
                continue
            words = [[r"(?:saint|st\.?)" if w.lower() == "saint" else re.escape(w) for w in p.split()] for p in parts]
            body = r"\s*(?:\band\b|&)\s*".join(r"\s+".join(w) for w in words)
            found.append((re.compile(rf"(?<!\w){body}(?!\w)", re.IGNORECASE), f" {_AND_MARK} ".join(parts)))
    return found


def _protect_and_names(text: str) -> str:
    if "&" not in text and not re.search(r"\band\b", text, re.IGNORECASE):
        return text
    for pattern, canonical in _and_names():
        text = pattern.sub(canonical, text)
    return text


def _segment_countries(segment: str) -> frozenset[str]:
    """`location_countries` of one segment (one place)."""
    names = countries_in(segment)
    name_hints, code_hints, rest = _subdivision_hints(segment)
    if names:
        # a code that contradicts the country name is a second reading ("Panama City, FL" -> {PA, US})
        return frozenset(names | code_hints) if code_hints and not code_hints & names else names
    if (bare := _BARE_CODE.match(segment)) and (ccs := _code_countries(bare.group(1))):
        return ccs
    hints = name_hints | code_hints
    cities, major = _city_countries(rest)
    if hints:
        return frozenset(cities & hints or cities | hints) if cities else frozenset(hints)
    return frozenset(major)  # a minor town alone ("Kent", "Limburg") does not decide the country


@lru_cache(maxsize=65536)
def location_countries(text: str | None) -> frozenset[str]:
    """ISO-2 codes a free-text job location points to; empty when unknown.

    The location is split into segments (";", "|", "/", "&", "and", "or", newlines; country names containing
    "and" are kept whole); segments of workplace words only ("Remote", "Hybrid") are skipped, and the result is
    the union of the segments' countries, or empty when any segment is unknown. In a segment, country names win
    (plus a contradicting code after a comma: "Panama City, FL" -> {PA, US}). Otherwise subdivision hints H (US
    states, Canadian provinces, Australian states, codes after a comma) and city countries C: C & H when both are
    found (C | H if they don't overlap), else H; without hints, only major cities count ("London" -> {GB}), so
    a small town alone ("Kent") leaves the segment unknown.
    """
    if not text or not text.strip():
        return frozenset()
    found: set[str] = set()
    for segment in _SEGMENT_SEP.split(_protect_and_names(text)):
        segment = segment.replace(_AND_MARK, "and")
        countries = _segment_countries(segment)
        if not countries:
            if all(w in _WORKPLACE_WORDS for w in fold_words(segment).split()):
                continue  # names no place
            return frozenset()
        found |= countries
    return frozenset(found)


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
