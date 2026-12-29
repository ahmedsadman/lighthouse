"""Per-user eligibility rules (spec section 10.3). Pure logic, no I/O."""

import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
from typing import Literal

from lighthouse.matching import geo
from lighthouse.sources.base import ARBEITNOW_VISA_TAG


@dataclass(frozen=True)
class UserProfile:
    user_id: int
    residence_country: str | None
    timezone: str | None
    citizenships: frozenset[str]
    targets: tuple[tuple[str, str | None], ...]


@dataclass(frozen=True)
class ClassifiedJob:
    relocation_support: bool | None
    visa_sponsorship: str | None
    work_auth_requirements: list[dict]
    work_mode: str | None
    remote_scope_type: str | None
    remote_scope_values: list
    locations: list[dict]
    source_tags: tuple[str, ...]


@dataclass(frozen=True)
class Eligibility:
    match_kind: Literal["relocation", "remote"]
    remote_label: Literal["worldwide", "your_region", "unspecified"] | None


def _user_countries(user: UserProfile) -> set[str]:
    countries = {geo.norm_country(c) for c in user.citizenships}
    if user.residence_country:
        countries.add(geo.norm_country(user.residence_country))
    countries.discard("")
    return countries


def authorized(user: UserProfile, requirements: list[dict]) -> bool:
    if not requirements:
        return True
    countries = _user_countries(user)
    regions: set[str] = set()
    for c in countries:
        regions |= geo.regions_of(c)
    interpretable = False
    for req in requirements:
        scope = req.get("scope")
        value = req.get("value")
        if not isinstance(value, str) or scope not in ("country", "bloc", "region"):
            continue
        interpretable = True
        if scope == "country" and geo.norm_country(value) in countries:
            return True
        if scope in ("bloc", "region") and geo.fold(value) in regions:
            return True
    return not interpretable  # nothing interpretable: cannot exclude


def _timezone_label(job: ClassifiedJob, user: UserProfile, at: datetime) -> str:
    pairs = []
    for v in job.remote_scope_values:
        if isinstance(v, (list, tuple)) and len(v) == 2:
            try:
                lo, hi = float(v[0]), float(v[1])
            except (TypeError, ValueError):
                continue
            pairs.append((min(lo, hi), max(lo, hi)))
    offset = geo.utc_offset_hours(user.timezone, at)
    if not pairs or offset is None:
        return "your_region"  # cannot exclude
    return "your_region" if any(lo <= offset <= hi for lo, hi in pairs) else ""


def _unspecified_label(job: ClassifiedJob, user: UserProfile) -> str | None:
    """"unspecified", or None when the stated locations name countries and none of them is the residence or a
    target (spec 6). Unknown residence: cannot exclude."""
    residence = geo.norm_country(user.residence_country)
    named = {c for loc in job.locations if geo.is_country(c := geo.norm_country(loc.get("country")))}
    if not residence or not named:
        return "unspecified"
    wanted = {residence} | {geo.norm_country(country) for country, _ in user.targets}
    return "unspecified" if named & wanted else None


def remote_label(job: ClassifiedJob, user: UserProfile, at: datetime) -> str | None:
    """worldwide / your_region / unspecified, or None when the user is excluded."""
    scope = job.remote_scope_type
    if scope == "worldwide":
        return "worldwide"
    if scope not in ("countries", "regions", "timezones"):
        return _unspecified_label(job, user)
    if scope == "timezones":
        return _timezone_label(job, user, at) or None
    residence = geo.norm_country(user.residence_country)
    if not residence:
        return "your_region"  # unknown residence: cannot exclude
    values = job.remote_scope_values
    if scope == "countries":
        wanted = {geo.norm_country(v) for v in values if isinstance(v, str)}
        return "your_region" if not wanted or residence in wanted else None
    if scope == "regions":
        wanted = {geo.fold(v) for v in values if isinstance(v, str)}
        return "your_region" if not wanted or wanted & geo.regions_of(residence) else None


def _job_locations(job: ClassifiedJob) -> list[dict]:
    """Stated locations, plus the allowed countries of a remote job ("remote within Germany")."""
    locations = list(job.locations)
    if job.work_mode == "remote" and job.remote_scope_type == "countries":
        locations += [{"city": None, "country": c} for c in job.remote_scope_values if isinstance(c, str)]
    return locations


def _location_matches(job: ClassifiedJob, user: UserProfile) -> bool:
    for loc in _job_locations(job):
        country = geo.norm_country(loc.get("country"))
        if not country:
            continue
        job_city = loc.get("city") or None
        for target_country, target_city in user.targets:
            if geo.norm_country(target_country) != country:
                continue
            if job_city is None or target_city is None or geo.same_city(target_city, job_city):
                return True
    return False


def _relocation_eligible(job: ClassifiedJob, user: UserProfile) -> bool:
    supported = (
        job.relocation_support is True
        or job.visa_sponsorship == "yes"
        or ARBEITNOW_VISA_TAG in job.source_tags
    )
    return (
        supported
        and _location_matches(job, user)
        and authorized(user, job.work_auth_requirements)
    )


def evaluate(job: ClassifiedJob, user: UserProfile, at: datetime) -> Eligibility | None:
    if _relocation_eligible(job, user):
        return Eligibility("relocation", None)
    if job.work_mode == "remote" and authorized(user, job.work_auth_requirements):
        label = remote_label(job, user, at)
        if label is not None:
            return Eligibility("remote", label)
    return None


# ─── Location pre-filter (spec 5): facts once per candidate, then a cheap check per user ──

# Word separators inside a phrase: spaces, hyphens and Unicode dashes ("Asia-Pacific", "fully-distributed").
_SEP = r"[\s‐-―−-]+"


def _alternation(phrases: tuple[str, ...]) -> str:
    """Whole-word alternation of the phrases, longest first; a space in a phrase matches any `_SEP`."""
    ordered = sorted(phrases, key=len, reverse=True)
    return "|".join(_SEP.join(re.escape(w) for w in p.split()) for p in ordered)


def _words(phrases: tuple[str, ...]) -> re.Pattern[str]:
    return re.compile(rf"(?<!\w)(?:{_alternation(phrases)})(?!\w)", re.IGNORECASE)


# In the title or location: the job can be done from anywhere.
WORLDWIDE_WORDS: tuple[str, ...] = ("worldwide", "anywhere", "global", "globally", "international", "any location")
# In the description: a remote-scope phrase meaning anywhere ("global leader" or "fully remote" do not count).
WORLDWIDE_PHRASES: tuple[str, ...] = (
    "work from anywhere",
    "anywhere in the world",
    "remote worldwide",
    "remote globally",
    "remote anywhere",
    "worldwide remote",
    "globally remote",
    "fully distributed",
    "location independent",
    "regardless of location",
    "regardless of your location",
    "from any country",
    "from any location",
    "in any time zone",
    "in any timezone",
    "from any time zone",
    "from any timezone",
    "wherever you are",
    "wherever they are",
    "wherever you live",
    "wherever you're based",
    "wherever you’re based",
    "from wherever",
    "hire anywhere",
    "hire from anywhere",
    "hire globally",
    "hire worldwide",
    "hire internationally",
    "hiring globally",
    "hiring worldwide",
    "hiring internationally",
)
# Region names -> region tags of countries.json (`geo.REGIONS`).
REGION_NAMES: dict[str, str] = {
    "europe": "europe",
    "eu": "eu",
    "european union": "eu",
    "eea": "eea",
    "european economic area": "eea",
    "schengen": "schengen",
    "emea": "emea",
    "americas": "americas",
    "north america": "north_america",
    "latam": "latin_america",
    "latin america": "latin_america",
    "south america": "latin_america",
    "apac": "apac",
    "asia pacific": "apac",
    "asia": "asia",
    "middle east": "middle_east",
    "mena": "middle_east",
    "africa": "africa",
    "oceania": "oceania",
    "anz": "oceania",
}

_WORLDWIDE_WORDS = _words(WORLDWIDE_WORDS)
_WORLDWIDE_PHRASES = _words(WORLDWIDE_PHRASES)
_REGIONS = _words(tuple(REGION_NAMES))
_UTC_OFFSET = re.compile(r"(?<!\w)(?:utc|gmt) ?[+±‐-―−-] ?\d", re.IGNORECASE)
_REGION_OR_OFFSET = re.compile(f"{_REGIONS.pattern}|{_UTC_OFFSET.pattern}", re.IGNORECASE)
_SENTENCE_END = re.compile(r"[.!?;](?=\s)|\n")
_REMOTE_WORD = re.compile("remote", re.IGNORECASE)


def _regions_in(text: str) -> set[str]:
    """Region tags named in the text. The case-insensitive match can be wider than `str.lower` (a Turkish dotted
    "İ" matches "i" but lowercases to "i̇"), so the matched words are folded and unknown keys skipped."""
    found = set()
    for m in _REGIONS.finditer(text):
        tag = REGION_NAMES.get(" ".join(re.split(_SEP, geo.fold(m.group(0)))))
        if tag is not None:
            found.add(tag)
    return found


@dataclass(frozen=True)
class LocationFacts:
    """What a candidate says about where it can be done. Built once per candidate by `location_facts`."""

    countries: frozenset[str]  # `geo.location_countries` of the location; empty = unknown
    looks_remote: bool
    worldwide: bool = False
    regions: frozenset[str] = frozenset()  # region tags named in the title/location or a remote sentence
    utc_offset: bool = False  # an explicit UTC/GMT offset in the title/location or a remote sentence
    region_named: bool = False  # a region is named in the title or location itself
    location: str = ""  # folded location, for target city mentions
    mentioned: frozenset[str] = frozenset()  # countries the description names, by name or by a major city
    description: str = ""  # folded description, for target city mentions


def location_facts(title: str | None, location_raw: str | None, description: str | Callable[[], str] | None,
                   looks_remote: bool) -> LocationFacts:
    """Facts for `location_keep`. Only remote-looking jobs need the worldwide/region/offset facts, so only they
    have their title scanned for them. The description is scanned once, and only when the location is known
    (an unknown one is kept anyway): for countries and major cities it names, and for a remote job, for
    worldwide phrases and for regions and offsets in a sentence (or list item) that says "remote". `description`
    may be a callable, called only then (a stored description is decompressed only when needed)."""
    countries = geo.location_countries(location_raw)
    location = geo.fold(location_raw or "")
    worldwide, named, offset = False, set(), False
    if looks_remote:
        head = f"{title or ''}\n{location_raw or ''}"
        worldwide = _WORLDWIDE_WORDS.search(head) is not None
        named = _regions_in(head)
        offset = _UTC_OFFSET.search(head) is not None
    regions = set(named)
    mentioned, folded = frozenset(), ""
    if callable(description):
        description = description() if countries or named else None
    if description and (countries or named):
        folded = geo.fold(description)
        mentioned = geo.countries_named(description, folded) | geo.major_city_countries(description)
        if looks_remote:
            worldwide = worldwide or _WORLDWIDE_PHRASES.search(description) is not None
            if _REGION_OR_OFFSET.search(description):  # most descriptions name none: skip the sentence split
                for sentence in _SENTENCE_END.split(description):
                    if _REMOTE_WORD.search(sentence):
                        regions |= _regions_in(sentence)
                        offset = offset or _UTC_OFFSET.search(sentence) is not None
    return LocationFacts(countries, looks_remote, worldwide, frozenset(regions), offset, bool(named), location,
                         mentioned, folded)


def _target_city_named(location: str, user: UserProfile) -> bool:
    cities = [v for _, city in user.targets if city for v in geo.city_variants(city)]
    pattern = geo.name_pattern(cities)
    return bool(location and pattern and pattern.search(location))


@lru_cache(maxsize=1024)
def _user_regions(user: UserProfile) -> frozenset[str]:
    """Region tags of the residence and of every target country."""
    countries = [user.residence_country or "", *(country for country, _ in user.targets)]
    return frozenset().union(*(geo.regions_of(geo.norm_country(c)) for c in countries))


def location_keep(facts: LocationFacts, user: UserProfile) -> bool:
    """Cheap pre-LLM check, loose on purpose (doubt -> keep). A job whose location names no known country (nor,
    for a remote job, a region) is kept. A target country or city in the location or the description keeps any
    job (description countries include those of major cities named there); otherwise an onsite/hybrid job is
    rejected, and a remote job needs the residence country in its location, a worldwide scope, a region of the
    residence or a target country, or a stated UTC offset. Unknown residence keeps every remote job."""
    if not facts.countries and not (facts.looks_remote and facts.region_named):
        return True
    targets = {geo.norm_country(country) for country, _ in user.targets}
    if (facts.countries | facts.mentioned) & targets:
        return True
    if _target_city_named(facts.location, user) or _target_city_named(facts.description, user):
        return True
    if not facts.looks_remote:
        return False
    residence = geo.norm_country(user.residence_country)
    if not residence or residence in facts.countries or facts.worldwide or facts.utc_offset:
        return True
    return bool(facts.regions & _user_regions(user))
