import json
import logging
import sys

from lighthouse.logging import JsonFormatter, configure_logging


def record(msg, *args, exc_info=None, name="lighthouse.x"):
    return logging.LogRecord(name, logging.INFO, __file__, 1, msg, args, exc_info)


def test_plain_message_becomes_json_line():
    line = JsonFormatter().format(record("fetched %d jobs", 3))
    data = json.loads(line)
    assert data["message"] == "fetched 3 jobs" and data["level"] == "INFO" and data["logger"] == "lighthouse.x"
    assert data["ts"].endswith("Z")


def test_json_object_message_is_merged():
    line = JsonFormatter().format(record(json.dumps({"event": "run_finished", "run_id": 4}), name="lighthouse.run"))
    data = json.loads(line)
    assert data["event"] == "run_finished" and data["run_id"] == 4 and "message" not in data
    assert data["logger"] == "lighthouse.run"


def test_exception_included():
    try:
        raise ValueError("bad")
    except ValueError:
        line = JsonFormatter().format(record("failed", exc_info=sys.exc_info()))
    assert "ValueError: bad" in json.loads(line)["exc"]


def test_configure_logging_installs_one_json_handler():
    root = logging.getLogger()
    saved_handlers, saved_level = root.handlers[:], root.level
    try:
        configure_logging("DEBUG")
        configure_logging("INFO")
        ours = [h for h in root.handlers if isinstance(h.formatter, JsonFormatter)]
        assert len(ours) == 1 and root.level == logging.INFO
    finally:
        root.handlers[:] = saved_handlers
        root.setLevel(saved_level)


def test_payload_cannot_override_reserved_keys():
    msg = json.dumps({"ts": "x", "level": "nope", "logger": "fake", "event": "e"})
    data = json.loads(JsonFormatter().format(record(msg, name="lighthouse.run")))
    assert (data["level"], data["logger"], data["event"]) == ("INFO", "lighthouse.run", "e")
    assert data["ts"] != "x"
