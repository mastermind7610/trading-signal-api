"""Log output: one strict JSON object per line on stderr, for the API and the daily run."""

import json
import logging
import runpy
import sys
from datetime import date, datetime

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from main import app
from pipeline.mongo_repository import MONGODB_URI_ENV_VAR
from routes.auth import API_KEY_ENV_VAR
from services import signal as signal_service
from services.logging_config import LOG_LEVEL_ENV_VAR, configure_logging

LOGGER = "tests.logging_config"


@pytest.fixture(autouse=True)
def _root_logger_restored(monkeypatch):
    """Every test here configures the root logger; put it back afterwards so
    no other test sees the handler."""
    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    monkeypatch.delenv(LOG_LEVEL_ENV_VAR, raising=False)
    yield
    root.handlers[:] = handlers
    root.setLevel(level)


def _not_json(constant):
    raise ValueError(f"{constant} is not JSON")


def _log_lines(capsys) -> list[dict]:
    """Each line written to stderr, parsed as strict JSON (NaN and Infinity rejected)."""
    err = capsys.readouterr().err
    return [json.loads(line, parse_constant=_not_json) for line in err.splitlines()]


def test_a_record_is_one_json_line_with_its_extra_fields(capsys):
    configure_logging()

    logging.getLogger("services.signal").info(
        "trading_signal_generated",
        extra={"symbol": "AAPL", "signal": "HOLD", "confidence": 0.5},
    )

    [line] = _log_lines(capsys)
    assert list(line)[:4] == ["time", "level", "logger", "message"]
    assert datetime.fromisoformat(line["time"]).utcoffset().total_seconds() == 0
    assert line["level"] == "INFO"
    assert line["logger"] == "services.signal"
    assert line["message"] == "trading_signal_generated"
    assert (line["symbol"], line["signal"], line["confidence"]) == ("AAPL", "HOLD", 0.5)


def test_message_arguments_are_filled_in(capsys):
    configure_logging()

    logging.getLogger(LOGGER).warning(
        "ledger_storage_unavailable %s: %s", "ServerSelectionTimeoutError", "timed out"
    )

    [line] = _log_lines(capsys)
    assert line["message"] == "ledger_storage_unavailable ServerSelectionTimeoutError: timed out"


def test_an_exception_is_written_with_its_traceback(capsys):
    configure_logging()

    try:
        raise ValueError("Open and Close columns are required.")
    except ValueError:
        logging.getLogger(LOGGER).exception("request_failed")

    [line] = _log_lines(capsys)
    assert line["level"] == "ERROR"
    assert "Traceback" in line["exception"]
    assert "ValueError: Open and Close columns are required." in line["exception"]


def test_non_finite_numbers_keep_the_line_valid_json(capsys):
    configure_logging()

    logging.getLogger(LOGGER).info(
        "trading_signal_generated",
        extra={"ma_50": float("nan"), "rolling_volatility": float("inf")},
    )

    [line] = _log_lines(capsys)
    assert (line["ma_50"], line["rolling_volatility"]) == ("nan", "inf")


def test_values_json_has_no_type_for_are_written_as_text(capsys):
    configure_logging()

    logging.getLogger(LOGGER).info("day_recorded", extra={"trade_date": date(2026, 11, 27)})

    [line] = _log_lines(capsys)
    assert line["trade_date"] == "2026-11-27"


def test_an_extra_field_cannot_replace_a_standard_one(capsys):
    configure_logging()

    logging.getLogger(LOGGER).info("event", extra={"level": "spoofed"})

    [line] = _log_lines(capsys)
    assert line["level"] == "INFO"


def test_configuring_twice_still_writes_each_line_once(capsys):
    configure_logging()
    configure_logging()

    logging.getLogger(LOGGER).info("event")

    assert [line["message"] for line in _log_lines(capsys)] == ["event"]


def test_the_level_comes_from_log_level(monkeypatch, capsys):
    monkeypatch.setenv(LOG_LEVEL_ENV_VAR, " warning ")
    configure_logging()

    logging.getLogger(LOGGER).info("dropped")
    logging.getLogger(LOGGER).warning("kept")

    assert [line["message"] for line in _log_lines(capsys)] == ["kept"]


def test_an_unknown_level_falls_back_to_info_and_says_so(monkeypatch, capsys):
    monkeypatch.setenv(LOG_LEVEL_ENV_VAR, "loud")
    configure_logging()

    logging.getLogger(LOGGER).info("kept")

    warning, kept = _log_lines(capsys)
    assert warning["level"] == "WARNING"
    assert warning["message"] == "unknown_log_level"
    assert (warning["requested"], warning["using"]) == ("LOUD", "INFO")
    assert kept["message"] == "kept"


# Wiring: both entry points switch it on when they start.


def test_the_api_logs_as_json_once_started(monkeypatch, capsys):
    monkeypatch.delenv(API_KEY_ENV_VAR, raising=False)

    with TestClient(app):
        pass

    # The startup check that reports a missing key logs from `main`.
    [line] = [line for line in _log_lines(capsys) if line["logger"] == "main"]
    assert line["level"] == "ERROR"
    assert line["message"].startswith(f"{API_KEY_ENV_VAR} is not set")


def test_a_signal_decision_is_logged_with_its_fields(monkeypatch, capsys):
    prices = pd.DataFrame({"Close": [100.0 + day for day in range(60)]})
    monkeypatch.setattr(signal_service, "get_price_data", lambda symbol: prices)

    with TestClient(app) as client:
        response = client.post("/signal", json={"symbol": "aapl"})

    assert response.status_code == 200
    [line] = [line for line in _log_lines(capsys) if line["logger"] == "services.signal"]
    assert line["message"] == "trading_signal_generated"
    assert line["symbol"] == "AAPL"
    assert line["signal"] == response.json()["signal"]
    assert line["reason"] == response.json()["reason"]
    assert line["latest_close"] == 159.0


def test_the_daily_run_command_logs_as_json(monkeypatch, capsys):
    # An unknown level makes configure_logging() write a line of its own, and
    # without a connection string the run stops before fetching anything.
    monkeypatch.setenv(LOG_LEVEL_ENV_VAR, "loud")
    monkeypatch.delenv(MONGODB_URI_ENV_VAR, raising=False)
    monkeypatch.setattr(sys, "argv", ["python -m pipeline", "SPY"])

    with pytest.raises(SystemExit) as exited:
        runpy.run_module("pipeline", run_name="__main__")

    assert exited.value.code == 2
    first, *rest = capsys.readouterr().err.splitlines()
    assert json.loads(first)["message"] == "unknown_log_level"
    # The command's own message to the user stays plain text.
    assert rest[0].startswith(f"{MONGODB_URI_ENV_VAR} is not set.")
