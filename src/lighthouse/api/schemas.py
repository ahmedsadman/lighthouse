from datetime import datetime
from typing import Annotated, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import AfterValidator, BaseModel, Field, StringConstraints

from lighthouse.matching import geo

MIN_PASSWORD_LENGTH = 8


def _normalize_email(value: str) -> str:
    value = value.strip().lower()
    local, sep, domain = value.partition("@")
    if not sep or not local or "." not in domain or "@" in domain or " " in value:
        raise ValueError("invalid email address")
    return value


Email = Annotated[str, StringConstraints(max_length=254), AfterValidator(_normalize_email)]


class RegisterIn(BaseModel):
    email: Email
    password: str = Field(min_length=MIN_PASSWORD_LENGTH, max_length=256)


class LoginIn(BaseModel):
    email: Email
    password: str = Field(max_length=256)


class StatusOut(BaseModel):
    status: str


# ---- settings ----

MAX_TITLE_LENGTH = 120


def _country(value: str) -> str:
    value = geo.norm_country(value)
    if not geo.is_country(value):
        raise ValueError("unknown country code")
    return value


def _timezone(value: str) -> str:
    value = value.strip()
    try:
        ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        raise ValueError("unknown timezone") from None
    return value


CountryCode = Annotated[str, AfterValidator(_country)]


class MeOut(BaseModel):
    id: int
    email: str
    is_admin: bool
    status: str
    residence_country: str | None
    timezone: str | None
    min_yoe: int | None
    focus: str
    citizenships: list[str]
    next_run_at: datetime | None
    last_updated_at: datetime | None
    pending_approvals: int | None = None  # admins only: users waiting for approval


class ProfileIn(BaseModel):
    residence_country: CountryCode
    timezone: Annotated[str, AfterValidator(_timezone)]
    citizenships: list[CountryCode] = Field(max_length=300)


class MinYoeIn(BaseModel):
    min_yoe: int | None = Field(ge=0, le=40)


class FocusIn(BaseModel):
    focus: Literal["relocation", "remote", "both"]


class LocationIn(BaseModel):
    country: CountryCode
    city: Annotated[str | None, StringConstraints(strip_whitespace=True, max_length=120)] = None


class LocationOut(BaseModel):
    id: int
    country: str
    city: str | None


class TitleIn(BaseModel):
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_TITLE_LENGTH)]


class TitleOut(BaseModel):
    id: int
    title: str


class JobPlace(BaseModel):
    city: str | None
    country: str | None  # ISO-2


class JobRow(BaseModel):
    id: int
    url: str
    posted_at: datetime | None
    posted_at_approx: bool
    title: str
    extra_roles: int
    company: str
    location: str
    match_kind: str
    badge: str
    remote_label: str | None
    requirements: list[str]
    yoe_min: int | None
    yoe_max: int | None
    source: str
    source_label: str
    viewed: bool
    closed: bool
    new: bool
    # summary for the verdict line: the location to show (a target location when one matches) and counts,
    # so long multi-country lists never travel with the list
    place: JobPlace | None
    locations_count: int
    work_mode: str | None
    remote_scope_type: str | None
    remote_scope_count: int


class JobsOut(BaseModel):
    items: list[JobRow]
    total: int
    new_count: int = 0  # new jobs under the same filters
    new_since: datetime | None = None  # when the run that made them new finished


class JobEvidence(BaseModel):
    relocation: str | None = None
    visa: str | None = None
    listed_with_visa: bool = False  # the source itself tags the job as offering visa sponsorship (Arbeitnow)


class JobDetail(BaseModel):
    id: int
    url: str
    titles: list[str]
    company: str
    locations: list[JobPlace]
    location_raw: str | None
    work_mode: str | None
    remote_scope_type: str | None
    remote_scope_values: list  # ISO-2 codes, region keys, or [from, to] UTC offset pairs
    evidence: JobEvidence
    visa_sponsorship: str | None
    relocation_support: bool | None
    requirements: list[str]
    yoe_min: int | None
    yoe_max: int | None
    source: str
    source_label: str
    posted_at: datetime | None
    posted_at_approx: bool
    match_kind: str
    badge: str
    remote_label: str | None
    viewed: bool
    closed: bool
    new: bool


class JobIdsOut(BaseModel):
    job_ids: list[int]


class JobIdsIn(BaseModel):
    job_ids: list[int] = Field(max_length=1000)
