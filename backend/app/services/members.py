from __future__ import annotations

import secrets
from datetime import datetime, timedelta, timezone
from string import ascii_uppercase, digits

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.api.deps import Principal
from app.core.errors import ApiError, ErrorCode
from app.core.redis_client import bump_authz_version
from app.core.time_utils import isoformat_cst
from app.db.enums import JoinRequestStatus, ProjectRole, ProjectStatus
from app.db.models import JoinRequest, Project, ProjectInvite, ProjectMember, User
from app.services.access import ensure_project_access, is_project_teacher

_INVITE_ALPHABET = ascii_uppercase + digits
_INVITE_CODE_LENGTH = 10


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _require_manager(db: Session, principal: Principal, project_id: int) -> Project:
    project = ensure_project_access(db, principal, project_id)
    if "principal" in principal.roles:
        return project
    if not is_project_teacher(db, principal.user.id, project_id):
        raise ApiError(ErrorCode.ACTION_FORBIDDEN)
    return project


def _active_member(db: Session, project_id: int, user_id: int) -> ProjectMember | None:
    return db.execute(
        select(ProjectMember).where(
            ProjectMember.project_id == project_id,
            ProjectMember.user_id == user_id,
            ProjectMember.quit_at.is_(None),
        )
    ).scalars().first()


def _member_payload(member: ProjectMember, user: User) -> dict:
    return {
        "user_id": member.user_id,
        "name": user.name,
        "account": user.account,
        "role_in_project": member.role_in_project.value,
        "joined_at": isoformat_cst(member.joined_at),
    }


def _join_payload(request_row: JoinRequest, user: User) -> dict:
    return {
        "id": request_row.id,
        "user": {"id": user.id, "name": user.name},
        "status": request_row.status.value,
        "role_in_project": (
            request_row.role_in_project.value if request_row.role_in_project else None
        ),
        "created_at": isoformat_cst(request_row.created_at),
    }


def update_member_role(
    db: Session,
    principal: Principal,
    project_id: int,
    target_user_id: int,
    role: ProjectRole,
) -> tuple[dict, str]:
    project = _require_manager(db, principal, project_id)
    if role == ProjectRole.LEADER:
        raise ApiError(ErrorCode.VALIDATION_ERROR, "负责人固定为项目创建者，不能通过成员管理调整")
    member = _active_member(db, project_id, target_user_id)
    if member is None:
        raise ApiError(ErrorCode.NOT_FOUND_OR_DENIED)
    if target_user_id == project.owner_id:
        raise ApiError(ErrorCode.ACTION_FORBIDDEN, "不能调整项目负责人的角色")

    previous = member.role_in_project.value
    if "principal" not in principal.roles:
        # 教师受限：只能管理普通成员，且不能把人提升为教师
        if member.role_in_project != ProjectRole.STUDENT or role != ProjectRole.STUDENT:
            raise ApiError(ErrorCode.ACTION_FORBIDDEN, "教师只能管理普通成员")

    if member.role_in_project != role:
        member.role_in_project = role
        db.commit()
        bump_authz_version(project_id)

    user = db.get(User, target_user_id)
    return _member_payload(member, user), previous


def remove_member(
    db: Session,
    principal: Principal,
    project_id: int,
    target_user_id: int,
) -> str:
    project = _require_manager(db, principal, project_id)
    member = _active_member(db, project_id, target_user_id)
    if member is None:
        raise ApiError(ErrorCode.NOT_FOUND_OR_DENIED)
    if target_user_id == project.owner_id:
        raise ApiError(ErrorCode.ACTION_FORBIDDEN, "不能移除项目负责人")
    if "principal" not in principal.roles and member.role_in_project != ProjectRole.STUDENT:
        raise ApiError(ErrorCode.ACTION_FORBIDDEN, "教师只能移除普通成员")

    previous = member.role_in_project.value
    member.quit_at = _utcnow()
    db.commit()
    bump_authz_version(project_id)
    return previous


def _new_invite_code(db: Session) -> str:
    for _ in range(20):
        code = "".join(secrets.choice(_INVITE_ALPHABET) for _ in range(_INVITE_CODE_LENGTH))
        exists = db.execute(
            select(ProjectInvite.id).where(ProjectInvite.code == code).limit(1)
        ).first()
        if exists is None:
            return code
    raise ApiError(ErrorCode.INTERNAL_ERROR, "邀请码生成失败，请重试")


def create_invite(
    db: Session,
    principal: Principal,
    project_id: int,
    *,
    max_uses: int,
    expires_in_hours: int,
) -> dict:
    _require_manager(db, principal, project_id)
    invite = ProjectInvite(
        project_id=project_id,
        code=_new_invite_code(db),
        max_uses=max_uses,
        used_count=0,
        expires_at=_utcnow() + timedelta(hours=expires_in_hours),
        created_by=principal.user.id,
    )
    db.add(invite)
    db.commit()
    db.refresh(invite)
    return {
        "code": invite.code,
        "expires_at": isoformat_cst(invite.expires_at),
        "max_uses": invite.max_uses,
        "used_count": invite.used_count,
    }


def join_project(
    db: Session,
    principal: Principal,
    *,
    invite_code: str,
) -> tuple[dict, int]:
    code = invite_code.strip().upper()
    invite = db.execute(
        select(ProjectInvite).where(ProjectInvite.code == code)
    ).scalars().first()
    if invite is None:
        raise ApiError(ErrorCode.NOT_FOUND_OR_DENIED, "邀请码无效")
    if invite.expires_at <= _utcnow():
        raise ApiError(ErrorCode.CONFLICT, "邀请码已过期")
    if invite.used_count >= invite.max_uses:
        raise ApiError(ErrorCode.CONFLICT, "邀请码使用次数已用完")

    project = db.get(Project, invite.project_id)
    if project is None:
        raise ApiError(ErrorCode.NOT_FOUND_OR_DENIED)
    if project.status in {ProjectStatus.REJECTED, ProjectStatus.CLOSING, ProjectStatus.ARCHIVED}:
        raise ApiError(ErrorCode.INVALID_STATE_TRANSITION, "项目当前不接受新成员")

    user_id = principal.user.id
    if _active_member(db, project.id, user_id) is not None:
        raise ApiError(ErrorCode.CONFLICT, "你已经是该项目成员")
    pending = db.execute(
        select(JoinRequest.id).where(
            JoinRequest.project_id == project.id,
            JoinRequest.user_id == user_id,
            JoinRequest.status == JoinRequestStatus.PENDING,
        ).limit(1)
    ).first()
    if pending is not None:
        raise ApiError(ErrorCode.CONFLICT, "已提交过加入申请，请等待审批")

    consumed = db.execute(
        update(ProjectInvite)
        .where(
            ProjectInvite.id == invite.id,
            ProjectInvite.used_count < ProjectInvite.max_uses,
            ProjectInvite.expires_at > _utcnow(),
        )
        .values(used_count=ProjectInvite.used_count + 1)
    )
    if consumed.rowcount == 0:
        db.rollback()
        raise ApiError(ErrorCode.CONFLICT, "邀请码已失效")

    request_row = JoinRequest(
        project_id=project.id,
        user_id=user_id,
        status=JoinRequestStatus.PENDING,
    )
    db.add(request_row)
    db.commit()
    db.refresh(request_row)
    return _join_payload(request_row, principal.user), project.id


def list_join_requests(
    db: Session,
    principal: Principal,
    project_id: int,
    *,
    status: JoinRequestStatus,
) -> list[dict]:
    _require_manager(db, principal, project_id)
    rows = db.execute(
        select(JoinRequest, User)
        .join(User, User.id == JoinRequest.user_id)
        .where(
            JoinRequest.project_id == project_id,
            JoinRequest.status == status,
        )
        .order_by(JoinRequest.created_at.desc(), JoinRequest.id.desc())
    ).all()
    return [_join_payload(request_row, user) for request_row, user in rows]


def review_join_request(
    db: Session,
    principal: Principal,
    project_id: int,
    request_id: int,
    *,
    approve: bool,
    role: ProjectRole,
) -> tuple[dict, str]:
    project = _require_manager(db, principal, project_id)
    request_row = db.get(JoinRequest, request_id)
    if request_row is None or request_row.project_id != project_id:
        raise ApiError(ErrorCode.NOT_FOUND_OR_DENIED)
    if request_row.status != JoinRequestStatus.PENDING:
        raise ApiError(ErrorCode.INVALID_STATE_TRANSITION, "该申请已处理")

    if approve:
        if role == ProjectRole.LEADER:
            raise ApiError(ErrorCode.VALIDATION_ERROR, "负责人固定为项目创建者，不能通过审批授予")
        if "principal" not in principal.roles and role != ProjectRole.STUDENT:
            raise ApiError(ErrorCode.ACTION_FORBIDDEN, "教师只能批准为普通成员")

        user = db.get(User, request_row.user_id)
        if user is None:
            raise ApiError(ErrorCode.NOT_FOUND_OR_DENIED)
        member = db.execute(
            select(ProjectMember).where(
                ProjectMember.project_id == project_id,
                ProjectMember.user_id == request_row.user_id,
            )
        ).scalars().first()
        if member is not None and member.quit_at is None:
            raise ApiError(ErrorCode.CONFLICT, "该用户已是项目成员")
        if member is None:
            member = ProjectMember(
                project_id=project_id,
                user_id=request_row.user_id,
                role_in_project=role,
            )
            db.add(member)
        else:
            member.quit_at = None
            member.role_in_project = role
            member.joined_at = _utcnow()
        request_row.status = JoinRequestStatus.APPROVED
        request_row.role_in_project = role
    else:
        request_row.status = JoinRequestStatus.REJECTED

    request_row.reviewed_by = principal.user.id
    request_row.reviewed_at = _utcnow()
    db.commit()
    db.refresh(request_row)
    if approve:
        bump_authz_version(project_id)

    user = db.get(User, request_row.user_id)
    return _join_payload(request_row, user), request_row.status.value
