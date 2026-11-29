"""Log output for the API and the daily run: one JSON object per line on stderr.

Nothing configured logging before this module, so the root logger had no
handler. Python's fallback then printed warnings as bare text, without the
fields passed with `extra=`, and dropped everything below WARNING, including
the line /signal logs for every decision. configure_logging() gives the root
logger a handler that writes each record, extra fields included, as one JSON
object per line, which Azure's log stream shows and Log Analytics can query.

uvicorn's own loggers are left as uvicorn sets them up: they do not pass
their records on to the root logger, so nothing is logged twice.
"""

import json
import logging
import math
import os
import sys
from datetime import UTC, datetime

LOG_LEVEL_ENV_VAR = "LOG_LEVEL"
DEFAULT_LOG_LEVEL = "INFO"

# Attributes every LogRecord has. Anything else on a record was passed with
# `extra=` and is written out as a field of its own.
_RECORD_ATTRIBUTES = frozenset(vars(logging.makeLogRecord({}))) | {"message", "asctime"}


def _json_value(value):
    # json.dumps writes NaN and Infinity as bare tokens, which are not JSON
    # and would make a log reader reject the whole line.
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    return value


class JsonFormatter(logging.Formatter):
    """Formats a record as one line of JSON: time, level, logger and message,
    then every field passed with `extra=`, then the exception, if any."""

    def format(self, record: logging.LogRecord) -> str:
        entry = {
            key: _json_value(value)
            for key, value in vars(record).items()
            if key not in _RECORD_ATTRIBUTES
        }
        # The standard fields win over an extra field of the same name.
        entry.update(
            {
                "time": datetime.fromtimestamp(record.created, UTC).isoformat(
                    timespec="milliseconds"
                ),
                "level": record.levelname,
                "logger": record.name,
                "message": record.getMessage(),
            }
        )
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)

        # Standard fields first, so every line starts the same way. Values
        # JSON has no type for (dates, for instance) are written as text.
        ordered = {key: entry.pop(key) for key in ("time", "level", "logger", "message")}
        ordered.update(entry)
        return json.dumps(ordered, default=str)


class _JsonStderrHandler(logging.StreamHandler):
    """Writes to whatever sys.stderr is when a record is emitted.

    A handler that kept the stream it started with would go on writing to a
    replaced or closed one, as happens when a test captures output.
    """

    def __init__(self) -> None:
        logging.Handler.__init__(self)
        self.setFormatter(JsonFormatter())

    @property
    def stream(self):
        return sys.stderr


def configure_logging() -> None:
    """Send every log record at or above LOG_LEVEL (default INFO) to stderr
    as JSON.

    Safe to call more than once: a second call replaces the handler the first
    one added instead of adding another, so no line is written twice. An
    unknown LOG_LEVEL falls back to INFO and says so in the log.
    """
    requested = os.environ.get(LOG_LEVEL_ENV_VAR, "").strip().upper() or DEFAULT_LOG_LEVEL
    level = logging.getLevelNamesMapping().get(requested)

    root = logging.getLogger()
    for handler in [h for h in root.handlers if isinstance(h, _JsonStderrHandler)]:
        root.removeHandler(handler)
    root.addHandler(_JsonStderrHandler())
    root.setLevel(logging.INFO if level is None else level)

    if level is None:
        logging.getLogger(__name__).warning(
            "unknown_log_level",
            extra={"requested": requested, "using": DEFAULT_LOG_LEVEL},
        )
