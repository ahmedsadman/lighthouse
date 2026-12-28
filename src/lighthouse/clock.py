from datetime import datetime, timezone


def utcnow() -> datetime:
    """The only source of "now" in application code (tz-aware UTC)."""
    return datetime.now(timezone.utc)
