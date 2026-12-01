from __future__ import annotations

import logging

from starlette.concurrency import run_in_threadpool
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request

from app.core.audit import write_audit
from app.core.context import get_request_id
from app.core.security import try_decode_access_token
from app.db.enums import AuditResult
from app.db.session import SessionLocal

logger = logging.getLogger(__name__)

MUTATING_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
SKIP_PATH_SUFFIXES = ("/auth/login", "/health")


class AuditMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)

        if request.method not in MUTATING_METHODS:
            return response
        if request.url.path.endswith(SKIP_PATH_SUFFIXES):
            return response

        try:
            actor_id = getattr(request.state, "actor_id", None)
            if actor_id is None:
                header = request.headers.get("Authorization", "")
                if header.lower().startswith("bearer "):
                    payload = try_decode_access_token(header[7:])
                    if payload and payload.get("sub"):
                        actor_id = int(payload["sub"])

            if response.status_code < 400:
                result = AuditResult.SUCCESS
            elif response.status_code in (403, 404):
                result = AuditResult.DENIED
            else:
                result = AuditResult.FAILED

            action = getattr(request.state, "audit_action", None) or f"{request.method} {request.url.path}"
            forwarded = request.headers.get("X-Forwarded-For")
            ip = forwarded.split(",")[0].strip() if forwarded else (request.client.host if request.client else None)

            def persist() -> None:
                db = SessionLocal()
                try:
                    write_audit(
                        db,
                        actor_id=actor_id,
                        action=action,
                        result=result,
                        request_id=get_request_id(),
                        target_type=getattr(request.state, "audit_target_type", None),
                        target_id=getattr(request.state, "audit_target_id", None),
                        scope=getattr(request.state, "audit_scope", None),
                        ip=ip,
                        detail=getattr(request.state, "audit_detail", None),
                    )
                finally:
                    db.close()

            await run_in_threadpool(persist)
        except Exception:
            logger.exception("audit write failed path=%s", request.url.path)

        return response
