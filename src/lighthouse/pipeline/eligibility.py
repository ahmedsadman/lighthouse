"""Per-user eligibility rules (spec section 10.3). Pure logic, no I/O."""

from dataclasses import dataclass
from datetime import datetime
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


def remote_label(job: ClassifiedJob, user: UserProfile, at: datetime) -> str | None:
    """worldwide / your_region / unspecified, or None when the user is excluded."""
    scope = job.remote_scope_type
    if scope == "worldwide":
        return "worldwide"
    if scope not in ("countries", "regions", "timezones"):
        return "unspecified"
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


def location_prefilter(location_raw: str | None, looks_remote: bool, user: UserProfile) -> bool:
    """Cheap pre-LLM check, loose on purpose (doubt -> keep). Rejects a non-remote job only when its location
    names at least one known country, none of them a user target, and no target city is mentioned."""
    if looks_remote or not location_raw or not location_raw.strip():
        return True
    named = geo.countries_in(location_raw)
    if not named or named & {geo.norm_country(country) for country, _ in user.targets}:
        return True
    cities = [v for _, city in user.targets if city for v in geo.city_variants(city)]
    pattern = geo.name_pattern(cities)
    return bool(pattern and pattern.search(geo.fold(location_raw)))
