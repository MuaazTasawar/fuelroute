"""Log output: one JSON object per line on servers, plain text on a PC. Both carry the request id."""

import json
import logging
from datetime import UTC, datetime

from . import request_id


class NotBusyFilter(logging.Filter):
    """Drops Django's line for a 503. It is an answer the API gives on purpose, and has its own line where it arose."""

    def filter(self, record: logging.LogRecord) -> bool:
        return getattr(record, "status_code", None) != 503


class RequestIDFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = request_id.current()
        return True


class JSONFormatter(logging.Formatter):
    """JSON escapes line breaks, so text from a client can never forge a second log line."""

    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "time": datetime.fromtimestamp(record.created, tz=UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "request_id": getattr(record, "request_id", "-"),
        }
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        return json.dumps(entry, ensure_ascii=False)
