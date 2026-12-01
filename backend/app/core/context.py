from __future__ import annotations

import secrets
from contextvars import ContextVar
from datetime import datetime, timezone

request_id_ctx: ContextVar[str] = ContextVar("request_id", default="-")


def new_request_id() -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d")
    return f"req_{stamp}_{secrets.token_hex(4)}"


def get_request_id() -> str:
    return request_id_ctx.get()
