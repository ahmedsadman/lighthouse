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
    assert s.openrouter_model == "deepseek/deepseek-v4.1-flash"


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
