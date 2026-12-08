from __future__ import annotations

from starlette.requests import Request
from sqlalchemy.orm import Session

from app.db.enums import AuditResult
from app.db.models import AuditLog


def client_ip(request: Request) -> str | None:
    forwarded = request.headers.get("X-Forwarded-For")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else None


def write_audit(
    db: Session,
    *,
    actor_id: int | None,
    action: str,
    result: AuditResult,
    request_id: str | None = None,
    target_type: str | None = None,
    target_id: str | None = None,
    scope: str | None = None,
    ip: str | None = None,
    detail: str | None = None,
) -> None:
    db.add(
        AuditLog(
            actor_id=actor_id,
            action=action,
            target_type=target_type,
            target_id=str(target_id) if target_id is not None else None,
            scope=scope,
            result=result,
            ip=ip,
            request_id=request_id,
            detail=detail,
        )
    )
    db.commit()
