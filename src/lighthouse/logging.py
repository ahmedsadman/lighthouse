"""JSON log lines for the worker and web processes."""

import json
import logging
import sys
from datetime import UTC, datetime

_RESERVED = frozenset({"ts", "level", "logger"})


class JsonFormatter(logging.Formatter):
    """One JSON object per line. A message that is itself a JSON object (e.g. `run_finished`) is merged in."""

    def format(self, record: logging.LogRecord) -> str:
        ts = datetime.fromtimestamp(record.created, UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
        data: dict = {"ts": ts, "level": record.levelname, "logger": record.name}
        message = record.getMessage()
        payload = None
        if message.startswith("{"):
            try:
                payload = json.loads(message)
            except ValueError:
                payload = None
        if isinstance(payload, dict):
            data.update({k: v for k, v in payload.items() if k not in _RESERVED})
        else:
            data["message"] = message
        if record.exc_info:
            data["exc"] = self.formatException(record.exc_info)
        return json.dumps(data, default=str)


def configure_logging(level: str = "INFO") -> None:
    """Send all logs to stderr as JSON lines. Idempotent: replaces a previously installed JSON handler."""
    root = logging.getLogger()
    root.handlers[:] = [h for h in root.handlers if not isinstance(h.formatter, JsonFormatter)]
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(JsonFormatter())
    root.addHandler(handler)
    root.setLevel(level)
