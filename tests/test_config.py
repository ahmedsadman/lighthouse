import pytest
from pydantic import ValidationError

from lighthouse.config import Settings, get_settings


def test_defaults(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    monkeypatch.setenv("SECRET_KEY", "s")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    s = Settings(_env_file=None)
    assert (s.poll_interval_hours, s.session_idle_minutes, s.retention_days, s.lookback_days) == (48, 30, 90, 60)
    assert s.database_url == "sqlite+aiosqlite:///data/lighthouse.db"
    assert s.himalayas_api_key == ""
    assert s.trust_cf_connecting_ip is False
    assert s.openrouter_model == "deepseek/deepseek-v4.1-flash-1214"
    assert s.openrouter_reasoning == "off"
    assert s.openrouter_provider_sort == "price"
    assert s.ats_dataset_url == "https://raw.githubusercontent.com/storesignalhq/ats-job-boards/main/boards.csv"
    assert s.ats_dataset_refresh_days == 30
    assert s.fetch_concurrency == 1
    assert s.app_version == ""


def test_app_version_comes_from_the_environment(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    monkeypatch.setenv("APP_VERSION", "0123abc")
    assert Settings(_env_file=None).app_version == "0123abc"


def test_fetch_concurrency_must_be_positive(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    monkeypatch.setenv("FETCH_CONCURRENCY", "4")
    assert Settings(_env_file=None).fetch_concurrency == 4
    monkeypatch.setenv("FETCH_CONCURRENCY", "0")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


@pytest.mark.parametrize("value", ["off", "default", "minimal", "low", "medium", "high"])
def test_openrouter_reasoning_accepts_known_values(monkeypatch, value):
    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    monkeypatch.setenv("OPENROUTER_REASONING", value.upper())
    assert Settings(_env_file=None).openrouter_reasoning == value


@pytest.mark.parametrize("value", ["", "none", "max", "on"])
def test_openrouter_reasoning_rejects_other_values(monkeypatch, value):
    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    monkeypatch.setenv("OPENROUTER_REASONING", value)
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


@pytest.mark.parametrize("value", ["price", "throughput", "latency", ""])
def test_openrouter_provider_sort_accepts_known_values(monkeypatch, value):
    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    monkeypatch.setenv("OPENROUTER_PROVIDER_SORT", value.title())
    assert Settings(_env_file=None).openrouter_provider_sort == value


@pytest.mark.parametrize("value", ["cheapest", "default", "speed"])
def test_openrouter_provider_sort_rejects_other_values(monkeypatch, value):
    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    monkeypatch.setenv("OPENROUTER_PROVIDER_SORT", value)
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_empty_ats_dataset_url_is_allowed(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    monkeypatch.setenv("ATS_DATASET_URL", "")
    assert Settings(_env_file=None).ats_dataset_url == ""


def test_missing_required_env_fails(monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.setenv("SECRET_KEY", "s")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_secret_key_is_optional(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    assert Settings(_env_file=None).secret_key == ""  # reserved; nothing signs with it


def test_get_settings_cached(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    monkeypatch.setenv("SECRET_KEY", "s")
    get_settings.cache_clear()
    assert get_settings() is get_settings()
    get_settings.cache_clear()


def test_tests_never_read_dotenv(tmp_path, monkeypatch):
    (tmp_path / ".env").write_text("OPENROUTER_API_KEY=from-dotenv\n")
    monkeypatch.chdir(tmp_path)
    with pytest.raises(ValidationError):
        Settings()  # the autouse fixture disables the env file, so the key is missing


def test_network_is_blocked_in_tests():
    import socket

    with pytest.raises(OSError, match="network disabled"):
        socket.getaddrinfo("openrouter.ai", 443)
