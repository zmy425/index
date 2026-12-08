from __future__ import annotations

import json

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select

from app.api.deps import DbSession, load_user_roles, require_function
from app.core.errors import ApiError, ErrorCode
from app.core.redis_client import bump_authz_version
from app.core.responses import envelope
from app.db.models import ProjectMember, Role, User, UserRole

router = APIRouter(tags=["admin"])


class UpdateRolesRequest(BaseModel):
    roles: list[str] = Field(min_length=1, max_length=3)


@router.get("/admin/users")
def list_users(
    db: DbSession,
    principal=require_function("admin:users:manage"),
    page: int = 1,
    page_size: int = 20,
    keyword: str | None = None,
) -> dict:
    del principal
    page = max(1, page)
    page_size = min(100, max(1, page_size))

    stmt = select(User)
    count_stmt = select(func.count()).select_from(User)
    if keyword:
        pattern = f"%{keyword}%"
        stmt = stmt.where(User.name.ilike(pattern) | User.account.ilike(pattern))
        count_stmt = count_stmt.where(User.name.ilike(pattern) | User.account.ilike(pattern))

    total = db.execute(count_stmt).scalar_one()
    users = list(
        db.execute(stmt.order_by(User.id).offset((page - 1) * page_size).limit(page_size)).scalars()
    )
    items = []
    for user in users:
        items.append(
            {
                "id": user.id,
                "name": user.name,
                "account": user.account,
                "roles": load_user_roles(db, user.id),
                "status": user.status.value,
            }
        )
    return envelope({"items": items, "page": page, "page_size": page_size, "total": total})


@router.put("/admin/users/{user_id}/roles")
def update_user_roles(
    user_id: int,
    body: UpdateRolesRequest,
    request: Request,
    db: DbSession,
    principal=require_function("admin:users:manage"),
) -> dict:
    del principal
    user = db.get(User, user_id)
    if user is None:
        raise ApiError(ErrorCode.NOT_FOUND_OR_DENIED)

    roles = list(db.execute(select(Role).where(Role.code.in_(set(body.roles)))).scalars())
    found = {role.code for role in roles}
    missing = set(body.roles) - found
    if missing:
        raise ApiError(
            ErrorCode.VALIDATION_ERROR,
            data={"errors": [{"field": "roles", "message": f"未知角色: {', '.join(sorted(missing))}"}]},
        )

    roles_before = load_user_roles(db, user.id)
    db.execute(delete(UserRole).where(UserRole.user_id == user.id))
    for role in roles:
        db.add(UserRole(user_id=user.id, role_id=role.id))

    project_ids = list(
        db.execute(
            select(ProjectMember.project_id).where(
                ProjectMember.user_id == user.id,
                ProjectMember.quit_at.is_(None),
            )
        ).scalars()
    )

    request.state.audit_action = "admin.user.roles.update"
    request.state.audit_target_type = "user"
    request.state.audit_target_id = str(user.id)
    request.state.audit_scope = "global"
    request.state.audit_detail = json.dumps(
        {"roles_before": roles_before, "roles_after": sorted(found)},
        ensure_ascii=False,
    )

    db.commit()
    for project_id in project_ids:
        bump_authz_version(project_id)
    return envelope(
        {
            "id": user.id,
            "name": user.name,
            "account": user.account,
            "roles": [role.code for role in roles],
            "status": user.status.value,
        }
    )
