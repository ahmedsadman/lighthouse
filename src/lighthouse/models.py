"""ORM models; schema mirrors spec section 14. Timestamps are UTC."""

from datetime import datetime

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from lighthouse.db import Base, UTCDateTime

NOW = text("CURRENT_TIMESTAMP")
FOCUS_VALUES = ("relocation", "remote", "both")


def _in(col: str, values: tuple[str, ...]) -> str:
    return f"{col} IN ({', '.join(repr(v) for v in values)})"


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint(_in("status", ("pending", "approved", "rejected", "suspended")), name="ck_users_status"),
        CheckConstraint("min_yoe IS NULL OR min_yoe >= 0", name="ck_users_min_yoe"),
        CheckConstraint(_in("focus", FOCUS_VALUES), name="ck_users_focus"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(collation="NOCASE"), unique=True)
    password_hash: Mapped[str]
    is_admin: Mapped[bool] = mapped_column(Boolean, server_default="0", default=False)
    status: Mapped[str] = mapped_column(String, server_default="pending", default="pending")
    approved_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    last_active_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    residence_country: Mapped[str | None]  # ISO-2
    timezone: Mapped[str | None]  # IANA
    min_yoe: Mapped[int | None]
    # What the person is looking for; only the Jobs page's default kind filter follows it (matching does not).
    focus: Mapped[str] = mapped_column(Text, server_default="both", default="both")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, server_default=NOW)


class Session(Base):
    __tablename__ = "sessions"
    __table_args__ = (Index("ix_sessions_user", "user_id"),)

    id: Mapped[str] = mapped_column(primary_key=True)  # SHA-256 of cookie token
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, server_default=NOW)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime)


class UserCitizenship(Base):
    __tablename__ = "user_citizenships"

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    country: Mapped[str] = mapped_column(primary_key=True)


class SearchLocation(Base):
    __tablename__ = "search_locations"
    __table_args__ = (
        Index("ux_search_locations", "user_id", "country", func.coalesce(text("city"), ""), unique=True),
        Index("ix_search_locations_country", "country"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    country: Mapped[str]
    city: Mapped[str | None]  # NULL = whole country


class SearchTitle(Base):
    __tablename__ = "search_titles"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    title: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, server_default=NOW)


class TitleChip(Base):
    __tablename__ = "title_chips"
    __table_args__ = (
        CheckConstraint(_in("origin", ("llm", "builtin")), name="ck_title_chips_origin"),
        UniqueConstraint("title_id", "chip_normalized"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    title_id: Mapped[int] = mapped_column(ForeignKey("search_titles.id", ondelete="CASCADE"))
    chip: Mapped[str]
    chip_normalized: Mapped[str]
    origin: Mapped[str]


class TitleWordCount(Base):
    __tablename__ = "title_word_counts"
    __table_args__ = {"sqlite_with_rowid": False}

    word: Mapped[str] = mapped_column(primary_key=True)
    count: Mapped[int]


BOARD_ORIGINS = ("dataset", "manual", "discovered")


class AtsBoard(Base):
    __tablename__ = "ats_boards"
    __table_args__ = (
        CheckConstraint(_in("ats", ("greenhouse", "ashby", "lever")), name="ck_ats_boards_ats"),
        CheckConstraint(_in("host", ("global", "eu")), name="ck_ats_boards_host"),
        CheckConstraint(_in("origin", BOARD_ORIGINS), name="ck_ats_boards_origin"),
        UniqueConstraint("ats", "slug"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    ats: Mapped[str]
    slug: Mapped[str]
    host: Mapped[str] = mapped_column(String, server_default="global", default="global")
    origin: Mapped[str]
    active: Mapped[bool] = mapped_column(Boolean, server_default="1", default=True)
    last_fetched_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    consecutive_failures: Mapped[int] = mapped_column(Integer, server_default="0", default=0)


class AppState(Base):
    """Small key/value store for worker bookkeeping (e.g. the ATS dataset's last check, change and hash)."""

    __tablename__ = "app_state"

    key: Mapped[str] = mapped_column(String, primary_key=True)
    value: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime)


class Job(Base):
    __tablename__ = "jobs"
    __table_args__ = (
        CheckConstraint(_in("gate_status", ("pending", "passed", "failed")), name="ck_jobs_gate_status"),
        CheckConstraint(_in("cls_status", ("pending", "done", "failed", "skipped")), name="ck_jobs_cls_status"),
        CheckConstraint(_in("visa_sponsorship", ("yes", "no", "not_mentioned")), name="ck_jobs_visa_sponsorship"),
        CheckConstraint(_in("work_mode", ("onsite", "hybrid", "remote")), name="ck_jobs_work_mode"),
        CheckConstraint(
            _in("remote_scope_type", ("worldwide", "countries", "regions", "timezones", "unspecified")),
            name="ck_jobs_remote_scope_type",
        ),
        UniqueConstraint("source", "source_job_id"),
        Index("ix_jobs_age", func.coalesce(text("posted_at"), text("first_seen_at"))),
        Index("ix_jobs_board", "ats_board_id", "last_seen_at"),
        Index("ix_jobs_dedup", "dedup_key"),
        Index("ix_jobs_duplicate_of", "duplicate_of"),
        Index("ix_jobs_pending", "cls_status", sqlite_where=text("cls_status = 'pending'")),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    source: Mapped[str]
    source_job_id: Mapped[str]
    ats_board_id: Mapped[int | None] = mapped_column(ForeignKey("ats_boards.id", ondelete="SET NULL"))
    url: Mapped[str]
    title_raw: Mapped[str]
    company_raw: Mapped[str | None]
    location_raw: Mapped[str | None]
    description_z: Mapped[bytes] = mapped_column(LargeBinary)  # zlib-compressed plain text
    content_hash: Mapped[str]
    listing_hash: Mapped[str | None] = mapped_column(Text)  # deferred (Greenhouse) jobs: listing fingerprint
    source_remote_flag: Mapped[bool | None] = mapped_column(Boolean)
    source_tags: Mapped[list] = mapped_column(JSON, server_default="[]", default=list)
    posted_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    posted_at_approx: Mapped[bool] = mapped_column(Boolean, server_default="0", default=False)
    first_seen_at: Mapped[datetime] = mapped_column(UTCDateTime, server_default=NOW)
    last_seen_at: Mapped[datetime] = mapped_column(UTCDateTime, server_default=NOW)
    closed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    dedup_key: Mapped[str | None]
    duplicate_of: Mapped[int | None] = mapped_column(ForeignKey("jobs.id", ondelete="SET NULL"))
    gate_status: Mapped[str] = mapped_column(String, server_default="pending", default="pending")
    gate_paths: Mapped[list] = mapped_column(JSON, server_default="[]", default=list)
    cls_status: Mapped[str] = mapped_column(String, server_default="pending", default="pending")
    cls_attempts: Mapped[int] = mapped_column(Integer, server_default="0", default=0)
    cls_error: Mapped[str | None]
    cls_content_hash: Mapped[str | None]
    classified_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    relocation_support: Mapped[bool | None] = mapped_column(Boolean)
    visa_sponsorship: Mapped[str | None]
    work_auth_requirements: Mapped[list | None] = mapped_column(JSON(none_as_null=True))
    work_mode: Mapped[str | None]
    employment_type: Mapped[str | None]
    remote_scope_type: Mapped[str | None]
    remote_scope_values: Mapped[list | None] = mapped_column(JSON(none_as_null=True))
    locations: Mapped[list | None] = mapped_column(JSON(none_as_null=True))
    titles: Mapped[list | None] = mapped_column(JSON(none_as_null=True))
    company: Mapped[str | None]
    requirements: Mapped[list | None] = mapped_column(JSON(none_as_null=True))
    yoe_min: Mapped[int | None]
    yoe_max: Mapped[int | None]
    evidence: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))


class PurgedJob(Base):
    __tablename__ = "purged_jobs"
    __table_args__ = {"sqlite_with_rowid": False}

    source: Mapped[str] = mapped_column(primary_key=True)
    source_job_id: Mapped[str] = mapped_column(primary_key=True)
    purged_at: Mapped[datetime] = mapped_column(UTCDateTime, server_default=NOW)


class Run(Base):
    __tablename__ = "runs"
    __table_args__ = (
        CheckConstraint(_in("trigger", ("scheduled", "manual")), name="ck_runs_trigger"),
        CheckConstraint(_in("status", ("queued", "running", "ok", "partial", "failed")), name="ck_runs_status"),
        # At most one queued or running run: two workers overlapping during a deploy cannot both start one.
        Index("ux_runs_one_active", text("(1)"), unique=True, sqlite_where=text("status IN ('queued', 'running')")),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    trigger: Mapped[str]
    status: Mapped[str] = mapped_column(String, server_default="queued", default="queued")
    queued_at: Mapped[datetime] = mapped_column(UTCDateTime, server_default=NOW)
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    heartbeat_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    jobs_fetched: Mapped[int] = mapped_column(Integer, server_default="0", default=0)
    jobs_classified: Mapped[int] = mapped_column(Integer, server_default="0", default=0)
    tokens_in: Mapped[int] = mapped_column(Integer, server_default="0", default=0)
    tokens_out: Mapped[int] = mapped_column(Integer, server_default="0", default=0)
    cost_usd: Mapped[float] = mapped_column(Float, server_default="0", default=0.0)
    details: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))  # funnel + per-source breakdown
    error_summary: Mapped[str | None] = mapped_column(Text)
    # Non-NULL: a worker shutdown stopped the run; the value is that worker's APP_VERSION (possibly ""). A worker of a
    # different, non-empty version restarts it (a deploy), spec 5.2.
    stopped_by_version: Mapped[str | None] = mapped_column(Text)
    # Token of the run process attempt that claimed the run (queued -> running); a stopping worker only fails a
    # running run its own run process claimed.
    claimed_by: Mapped[str | None] = mapped_column(Text)


class UserJob(Base):
    __tablename__ = "user_jobs"
    __table_args__ = (
        CheckConstraint(_in("match_kind", ("relocation", "remote")), name="ck_user_jobs_match_kind"),
        CheckConstraint(
            "remote_label IN ('worldwide', 'your_region', 'unspecified')", name="ck_user_jobs_remote_label"
        ),
        Index("ix_user_jobs_run", "run_id", "user_id"),
        Index("ix_user_jobs_job", "job_id"),  # delivery checks and purge cascades look rows up by job
        {"sqlite_with_rowid": False},
    )

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"), primary_key=True)
    match_kind: Mapped[str]
    remote_label: Mapped[str | None]
    run_id: Mapped[int | None] = mapped_column(ForeignKey("runs.id", ondelete="SET NULL"))
    first_shown_at: Mapped[datetime] = mapped_column(UTCDateTime, server_default=NOW)
    viewed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
