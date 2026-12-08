from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Query
from sqlalchemy import func, select

from app.api.deps import DbSession, require_function
from app.core.responses import envelope
from app.core.time_utils import CST, isoformat_cst
from app.db.models import AuditLog, User

router = APIRouter(tags=["audit"])


def _utc_naive(value: datetime) -> datetime:
    if value.tzinfo is None:
        value = value.replace(tzinfo=CST)
    return value.astimezone(timezone.utc).replace(tzinfo=None)


@router.get("/audit-logs")
def list_audit_logs(
    db: DbSession,
    principal=require_function("audit:view"),
    page: int = 1,
    page_size: int = 20,
    actor_id: int | None = None,
    action: str | None = None,
    target_type: str | None = None,
    from_: datetime | None = Query(default=None, alias="from"),
    to: datetime | None = None,
) -> dict:
    del principal
    page = max(1, page)
    page_size = min(100, max(1, page_size))

    filters = []
    if actor_id is not None:
        filters.append(AuditLog.actor_id == actor_id)
    if action:
        filters.append(AuditLog.action == action)
    if target_type:
        filters.append(AuditLog.target_type == target_type)
    if from_ is not None:
        filters.append(AuditLog.created_at >= _utc_naive(from_))
    if to is not None:
        filters.append(AuditLog.created_at <= _utc_naive(to))

    count_stmt = select(func.count()).select_from(AuditLog)
    stmt = select(AuditLog, User).outerjoin(User, AuditLog.actor_id == User.id)
    if filters:
        count_stmt = count_stmt.where(*filters)
        stmt = stmt.where(*filters)

    total = db.execute(count_stmt).scalar_one()
    rows = db.execute(
        stmt.order_by(AuditLog.id.desc()).offset((page - 1) * page_size).limit(page_size)
    ).all()
    items = [
        {
            "id": log.id,
            "actor": {"id": actor.id, "name": actor.name} if actor is not None else None,
            "action": log.action,
            "target_type": log.target_type,
            "target_id": log.target_id,
            "scope": log.scope,
            "result": log.result.value,
            "ip": log.ip,
            "request_id": log.request_id,
            "created_at": isoformat_cst(log.created_at),
        }
        for log, actor in rows
    ]
    return envelope({"items": items, "page": page, "page_size": page_size, "total": total})
