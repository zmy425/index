from __future__ import annotations

from collections.abc import Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import Principal
from app.core.authz import get_policy
from app.core.errors import ApiError, ErrorCode
from app.db.enums import ParseStatus, ProjectRole
from app.db.models import Material, Project, ProjectMember


def is_project_member(db: Session, user_id: int, project_id: int) -> bool:
    project = db.get(Project, project_id)
    if project is None:
        return False
    if project.owner_id == user_id:
        return True
    membership = db.execute(
        select(ProjectMember).where(
            ProjectMember.project_id == project_id,
            ProjectMember.user_id == user_id,
            ProjectMember.quit_at.is_(None),
        )
    ).scalars().first()
    return membership is not None


def is_project_teacher(db: Session, user_id: int, project_id: int) -> bool:
    project = db.get(Project, project_id)
    if project is None:
        return False
    if project.owner_id == user_id:
        return True
    membership = db.execute(
        select(ProjectMember).where(
            ProjectMember.project_id == project_id,
            ProjectMember.user_id == user_id,
            ProjectMember.quit_at.is_(None),
        )
    ).scalars().first()
    return membership is not None and membership.role_in_project in {
        ProjectRole.TEACHER,
        ProjectRole.LEADER,
    }


def ensure_project_access(db: Session, principal: Principal, project_id: int) -> Project:
    """项目范围门槛：院长可跨项目，教师/学生必须是项目成员；不满足统一 404。"""
    project = db.get(Project, project_id)
    if project is None:
        raise ApiError(ErrorCode.NOT_FOUND_OR_DENIED)
    if "principal" not in principal.roles and not is_project_member(
        db, principal.user.id, project_id
    ):
        raise ApiError(ErrorCode.NOT_FOUND_OR_DENIED)
    return project


def visible_document_ids(
    db: Session,
    *,
    project_id: int,
    roles: Iterable[str],
    user_id: int,
) -> list[str]:
    """问答检索的文档级白名单：项目范围 ∩ ready ∩ 密级 ∩ 上传人归属。"""
    rows = db.execute(
        select(Material.ragflow_doc_id, Material.classification, Material.uploader_id)
        .where(
            Material.project_id == project_id,
            Material.parse_status == ParseStatus.READY,
            Material.ragflow_doc_id.is_not(None),
        )
        .order_by(Material.id.asc())
    ).all()
    policy = get_policy()
    role_list = list(roles)
    visible: dict[str, None] = {}
    for doc_id, classification, uploader_id in rows:
        if not doc_id:
            continue
        if policy.classification_visible(
            role_list, classification.value, uploader_id == user_id
        ):
            visible[doc_id] = None
    return list(visible)


def ensure_material_visible(db: Session, principal: Principal, material: Material) -> Material:
    """角色 × 项目范围 × 密级三重判定；任一不满足统一按 404 隐藏资源。"""
    policy = get_policy()
    if not policy.can(principal.roles, "material:view"):
        raise ApiError(ErrorCode.NOT_FOUND_OR_DENIED)

    if "principal" not in principal.roles:
        if not is_project_member(db, principal.user.id, material.project_id):
            raise ApiError(ErrorCode.NOT_FOUND_OR_DENIED)

    is_uploader = material.uploader_id == principal.user.id
    if not policy.classification_visible(
        principal.roles, material.classification.value, is_uploader
    ):
        raise ApiError(ErrorCode.NOT_FOUND_OR_DENIED)

    return material