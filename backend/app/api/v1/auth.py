from __future__ import annotations

import time

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.api.deps import CurrentPrincipal, DbSession, load_user_roles
from app.core.audit import client_ip, write_audit
from app.core.authz import get_policy
from app.core.context import get_request_id
from app.core.errors import ApiError, ErrorCode
from app.core.responses import envelope
from app.core.redis_client import deny_token
from app.core.security import create_access_token, try_decode_access_token, verify_password
from app.db.enums import AuditResult, UserStatus
from app.db.models import ProjectMember, User

router = APIRouter(tags=["auth"])


class LoginRequest(BaseModel):
    account: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


def _user_payload(user: User, roles: list[str]) -> dict:
    return {
        "id": user.id,
        "name": user.name,
        "account": user.account,
        "roles": roles,
        "status": user.status.value,
    }


@router.post("/auth/login")
def login(body: LoginRequest, request: Request, db: DbSession) -> dict:
    user = db.execute(select(User).where(User.account == body.account)).scalar_one_or_none()
    if user is None or not verify_password(body.password, user.pwd_hash):
        write_audit(
            db,
            actor_id=user.id if user is not None else None,
            action="auth.login",
            result=AuditResult.FAILED,
            request_id=get_request_id(),
            target_type="user" if user is not None else None,
            target_id=str(user.id) if user is not None else None,
            ip=client_ip(request),
            detail='{"reason": "invalid_credentials"}',
        )
        raise ApiError(ErrorCode.UNAUTHENTICATED, "账号或密码错误")
    if user.status != UserStatus.ACTIVE:
        write_audit(
            db,
            actor_id=user.id,
            action="auth.login",
            result=AuditResult.FAILED,
            request_id=get_request_id(),
            target_type="user",
            target_id=str(user.id),
            ip=client_ip(request),
            detail='{"reason": "inactive"}',
        )
        raise ApiError(ErrorCode.UNAUTHENTICATED, "账号已停用")

    role_codes = load_user_roles(db, user.id)
    token, expires_in = create_access_token(user.id, role_codes)
    write_audit(
        db,
        actor_id=user.id,
        action="auth.login",
        result=AuditResult.SUCCESS,
        request_id=get_request_id(),
        target_type="user",
        target_id=str(user.id),
        ip=client_ip(request),
    )
    return envelope(
        {
            "token": token,
            "token_type": "Bearer",
            "expires_in": expires_in,
            "user": _user_payload(user, role_codes),
        }
    )


@router.get("/auth/me")
def me(principal: CurrentPrincipal, db: DbSession) -> dict:
    memberships = db.execute(
        select(ProjectMember.project_id, ProjectMember.role_in_project).where(
            ProjectMember.user_id == principal.user.id,
            ProjectMember.quit_at.is_(None),
        )
    ).all()
    payload = _user_payload(principal.user, principal.roles)
    payload["projects"] = [
        {"project_id": row.project_id, "role_in_project": row.role_in_project.value}
        for row in memberships
    ]
    payload["permissions_version"] = get_policy().version
    return envelope(payload)


@router.post("/auth/logout")
def logout(request: Request) -> dict:
    request.state.audit_action = "auth.logout"
    header = request.headers.get("Authorization", "")
    if header.lower().startswith("bearer "):
        payload = try_decode_access_token(header[7:])
        if payload and payload.get("jti") and payload.get("exp"):
            ttl = max(0, int(payload["exp"]) - int(time.time()))
            if ttl:
                deny_token(str(payload["jti"]), ttl)
    return envelope({"logged_out": True})
