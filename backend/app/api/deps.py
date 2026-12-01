from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.authz import get_policy
from app.core.errors import ApiError, ErrorCode
from app.core.redis_client import is_token_denied
from app.core.security import decode_access_token
from app.db.enums import UserStatus
from app.db.models import Role, User, UserRole
from app.db.session import get_db

bearer_scheme = HTTPBearer(auto_error=False)

DbSession = Annotated[Session, Depends(get_db)]


@dataclass
class Principal:
    user: User
    roles: list[str]


def load_user_roles(db: Session, user_id: int) -> list[str]:
    stmt = (
        select(Role.code)
        .join(UserRole, UserRole.role_id == Role.id)
        .where(UserRole.user_id == user_id)
    )
    return list(db.execute(stmt).scalars().all())


def get_principal(
    request: Request,
    db: DbSession,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)] = None,
) -> Principal:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise ApiError(ErrorCode.UNAUTHENTICATED)

    payload = decode_access_token(credentials.credentials)
    jti = payload.get("jti")
    if jti and is_token_denied(str(jti)):
        raise ApiError(ErrorCode.TOKEN_INVALID)

    subject = payload.get("sub")
    try:
        user_id = int(subject)
    except (TypeError, ValueError) as exc:
        raise ApiError(ErrorCode.TOKEN_INVALID) from exc

    user = db.get(User, user_id)
    if user is None or user.status != UserStatus.ACTIVE:
        raise ApiError(ErrorCode.TOKEN_INVALID)

    roles = load_user_roles(db, user.id)
    request.state.actor_id = user.id
    return Principal(user=user, roles=roles)


CurrentPrincipal = Annotated[Principal, Depends(get_principal)]


def require_function(function_code: str):
    def dependency(principal: CurrentPrincipal) -> Principal:
        if not get_policy().can(principal.roles, function_code):
            raise ApiError(ErrorCode.ACTION_FORBIDDEN)
        return principal

    return Depends(dependency)
