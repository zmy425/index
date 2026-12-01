from __future__ import annotations

import logging
import re

from app.core.config import get_settings
from app.core.context import get_request_id

BEARER_RE = re.compile(r"(Bearer\s+)[A-Za-z0-9._\-]+", re.IGNORECASE)
API_KEY_RE = re.compile(r"((?:api[_-]?key|authorization)[\"']?\s*[:=]\s*[\"']?)[A-Za-z0-9._\-]{8,}", re.IGNORECASE)


class MaskingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = API_KEY_RE.sub(r"\1***", BEARER_RE.sub(r"\1***", record.msg))
        if record.args:
            record.args = tuple(
                API_KEY_RE.sub(r"\1***", BEARER_RE.sub(r"\1***", str(a))) if isinstance(a, str) else a
                for a in record.args
            )
        return True


class RequestIdFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = get_request_id()
        return True


def setup_logging() -> None:
    settings = get_settings()
    handler = logging.StreamHandler()
    handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)s [%(request_id)s] %(name)s: %(message)s")
    )
    handler.addFilter(RequestIdFilter())
    handler.addFilter(MaskingFilter())

    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(settings.log_level.upper())
