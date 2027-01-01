from functools import lru_cache

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ATS_DATASET_URL = "https://raw.githubusercontent.com/storesignalhq/ats-job-boards/main/boards.csv"

# OPENROUTER_REASONING: "off" disables reasoning, "default" sends nothing (the model's own default), the rest are
# reasoning effort levels.
REASONING_CHOICES = ("off", "default", "minimal", "low", "medium", "high")
# OPENROUTER_PROVIDER_SORT: how OpenRouter orders providers; "" leaves OpenRouter's default load balancing.
PROVIDER_SORT_CHOICES = ("price", "throughput", "latency", "")


def _choice(value: str, choices: tuple[str, ...], name: str) -> str:
    normalised = str(value).strip().lower()
    if normalised not in choices:
        allowed = ", ".join(repr(c) for c in choices)
        raise ValueError(f"{name} must be one of {allowed}, not {value!r}")
    return normalised


def parse_reasoning(value: str) -> str:
    """Normalise and validate an OPENROUTER_REASONING value (raises ValueError)."""
    return _choice(value, REASONING_CHOICES, "reasoning")


def parse_provider_sort(value: str) -> str:
    """Normalise and validate an OPENROUTER_PROVIDER_SORT value (raises ValueError)."""
    return _choice(value, PROVIDER_SORT_CHOICES, "provider sort")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    openrouter_api_key: str
    # chosen by scripts/benchmark_models.py (reasoning off, cheapest provider), see README
    openrouter_model: str = "deepseek/deepseek-v4.1-flash-1214"
    openrouter_reasoning: str = "off"  # one of REASONING_CHOICES
    openrouter_provider_sort: str = "price"  # one of PROVIDER_SORT_CHOICES
    poll_interval_hours: int = 48
    session_idle_minutes: int = 30
    secret_key: str = ""  # reserved; currently unused (sessions are opaque random tokens stored hashed in the DB)
    # CF-Connecting-IP for rate limiting; only safe when the origin accepts traffic from Cloudflare only
    trust_cf_connecting_ip: bool = False
    database_url: str = "sqlite+aiosqlite:///data/lighthouse.db"
    himalayas_api_key: str = ""
    retention_days: int = 90
    lookback_days: int = 60
    ats_dataset_url: str = ATS_DATASET_URL  # empty disables the automatic company-board import
    ats_dataset_refresh_days: int = 30
    fetch_concurrency: int = Field(default=1, ge=1)  # company boards fetched at once; 1 keeps memory lowest
    # Set by the image (commit SHA in CI builds), empty locally; a deploy restarts a run the previous release stopped.
    app_version: str = ""

    @field_validator("openrouter_reasoning")
    @classmethod
    def _check_reasoning(cls, v: str) -> str:
        return parse_reasoning(v)

    @field_validator("openrouter_provider_sort")
    @classmethod
    def _check_provider_sort(cls, v: str) -> str:
        return parse_provider_sort(v)


@lru_cache
def get_settings() -> Settings:
    return Settings()
