from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from app.api.deps import Principal, load_user_roles
from app.core.errors import ApiError, ErrorCode
from app.core.time_utils import isoformat_cst
from app.db.enums import (
    CloseRequestStatus,
    ProjectRole,
    ProjectStage,
    ProjectStatus,
    PublicScope,
    UserStatus,
)
from app.db.models import (
    Material,
    Project,
    ProjectClose,
    ProjectMember,
    Role,
    User,
    UserRole,
)
from app.engine.datasets import ensure_project_datasets
from app.engine.errors import EngineBusyError, EngineFailure
from app.services.access import ensure_project_access, is_project_teacher
from app.services.engine_errors import raise_engine_api_error

APPROVED_STATUSES = {
    ProjectStatus.ACTIVE,
    ProjectStatus.CLOSING,
    ProjectStatus.ARCHIVED,
}
TEACHER_PROJECT_ROLES = {ProjectRole.TEACHER, ProjectRole.LEADER}


def _validate_dates(start: date | None, end: date | None) -> None:
    if start and end and start > end:
        raise ApiError(
            ErrorCode.VALIDATION_ERROR,
            data={
                "errors": [
                    {"field": "planned_end", "message": "计划结束日期不能早于开始日期"}
                ]
            },
        )


def _owner_brief(db: Session, owner_id: int) -> dict:
    owner = db.get(User, owner_id)
    return {"id": owner_id, "name": owner.name if owner else ""}


def _my_role(
    project: Project,
    user_id: int,
    memberships: dict[int, ProjectRole],
) -> str | None:
    if project.owner_id == user_id:
        return ProjectRole.LEADER.value
    role = memberships.get(project.id)
    return role.value if role else None


def _memberships(
    db: Session,
    user_id: int,
    project_ids: list[int],
) -> dict[int, ProjectRole]:
    if not project_ids:
        return {}
    rows = db.execute(
        select(ProjectMember.project_id, ProjectMember.role_in_project).where(
            ProjectMember.user_id == user_id,
            ProjectMember.project_id.in_(project_ids),
            ProjectMember.quit_at.is_(None),
        )
    ).all()
    return {row.project_id: row.role_in_project for row in rows}


def _brief_payload(
    db: Session,
    project: Project,
    user_id: int,
    memberships: dict[int, ProjectRole],
) -> dict:
    return {
        "id": project.id,
        "name": project.name,
        "stage": project.stage.value,
        "status": project.status.value,
        "owner": _owner_brief(db, project.owner_id),
        "my_role_in_project": _my_role(project, user_id, memberships),
        "created_at": isoformat_cst(project.created_at),
    }


def project_payload(
    db: Session,
    project: Project,
    user_id: int,
    *,
    include_counts: bool = True,
) -> dict:
    memberships = _memberships(db, user_id, [project.id])
    payload = _brief_payload(db, project, user_id, memberships)
    payload.update(
        {
            "description": project.description,
            "goals": project.goals,
            "planned_start": project.planned_start.isoformat()
            if project.planned_start
            else None,
            "planned_end": project.planned_end.isoformat() if project.planned_end else None,
            "approved_at": isoformat_cst(project.approved_at),
            "mentor_id": project.mentor_id,
            "public_scope": project.public_scope.value,
        }
    )
    if include_counts:
        member_count = db.execute(
            select(func.count())
            .select_from(ProjectMember)
            .where(
                ProjectMember.project_id == project.id,
                ProjectMember.quit_at.is_(None),
            )
        ).scalar_one()
        material_count = db.execute(
            select(func.count())
            .select_from(Material)
            .where(Material.project_id == project.id)
        ).scalar_one()
        payload["member_count"] = member_count
        payload["material_count"] = material_count
    return payload


def _visibility_conditions(principal: Principal) -> list:
    statuses = [status.value for status in APPROVED_STATUSES]
    if "principal" in principal.roles:
        return []

    if "teacher" in principal.roles:
        member_ids = select(ProjectMember.project_id).where(
            ProjectMember.user_id == principal.user.id,
            ProjectMember.quit_at.is_(None),
            ProjectMember.role_in_project.in_(TEACHER_PROJECT_ROLES),
        )
    else:
        member_ids = select(ProjectMember.project_id).where(
            ProjectMember.user_id == principal.user.id,
            ProjectMember.quit_at.is_(None),
        )

    # 本人申报的项目、被指定的指导教师可看到未审批项目；其余成员仅能看到已审批项目
    return [
        or_(
            Project.owner_id == principal.user.id,
            Project.mentor_id == principal.user.id,
            and_(Project.id.in_(member_ids), Project.status.in_(statuses)),
        )
    ]


def visible_project_ids(db: Session, principal: Principal) -> list[int]:
    return list(
        db.execute(select(Project.id).where(*_visibility_conditions(principal))).scalars()
    )


def list_projects(
    db: Session,
    principal: Principal,
    *,
    page: int = 1,
    page_size: int = 10,
    stage: str | None = None,
    status: str | None = None,
    keyword: str | None = None,
) -> dict:
    page = max(1, page)
    page_size = min(100, max(1, page_size))

    conditions = _visibility_conditions(principal)
    if stage:
        try:
            conditions.append(Project.stage == ProjectStage(stage))
        except ValueError as exc:
            raise ApiError(ErrorCode.VALIDATION_ERROR, "stage 不合法") from exc
    if status:
        try:
            conditions.append(Project.status == ProjectStatus(status))
        except ValueError as exc:
            raise ApiError(ErrorCode.VALIDATION_ERROR, "status 不合法") from exc
    if keyword:
        conditions.append(Project.name.ilike(f"%{keyword.strip()}%"))

    total = db.execute(
        select(func.count()).select_from(Project).where(*conditions)
    ).scalar_one()
    projects = list(
        db.execute(
            select(Project)
            .where(*conditions)
            .order_by(Project.created_at.desc(), Project.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).scalars()
    )
    project_ids = [project.id for project in projects]
    memberships = _memberships(db, principal.user.id, project_ids)
    items = [
        _brief_payload(db, project, principal.user.id, memberships)
        for project in projects
    ]
    return {"items": items, "page": page, "page_size": page_size, "total": total}


def ensure_project_visible(db: Session, principal: Principal, project_id: int) -> Project:
    project = db.get(Project, project_id)
    if project is None:
        raise ApiError(ErrorCode.NOT_FOUND_OR_DENIED)
    if (
        "principal" in principal.roles
        or project.owner_id == principal.user.id
        or project.mentor_id == principal.user.id
    ):
        return project
    if project.status not in APPROVED_STATUSES:
        raise ApiError(ErrorCode.NOT_FOUND_OR_DENIED)
    ensure_project_access(db, principal, project_id)
    return project


def _is_student_only(principal: Principal) -> bool:
    return "teacher" not in principal.roles and "principal" not in principal.roles


def _mentor_validation_error(message: str) -> ApiError:
    return ApiError(
        ErrorCode.VALIDATION_ERROR,
        data={"errors": [{"field": "mentor_id", "message": message}]},
    )


def _validate_mentor(db: Session, mentor_id: int, owner_id: int) -> None:
    if mentor_id == owner_id:
        raise _mentor_validation_error("指导教师不能是项目负责人本人")
    mentor = db.get(User, mentor_id)
    if mentor is None or mentor.status != UserStatus.ACTIVE:
        raise _mentor_validation_error("指导教师不存在或已停用")
    if "teacher" not in load_user_roles(db, mentor_id):
        raise _mentor_validation_error("指导教师必须具有教师角色")


def _ensure_mentor_member(db: Session, project_id: int, mentor_id: int) -> None:
    existing = db.execute(
        select(ProjectMember).where(
            ProjectMember.project_id == project_id,
            ProjectMember.user_id == mentor_id,
            ProjectMember.quit_at.is_(None),
        )
    ).scalars().first()
    if existing is None:
        db.add(
            ProjectMember(
                project_id=project_id,
                user_id=mentor_id,
                role_in_project=ProjectRole.TEACHER,
            )
        )


def create_project(
    db: Session,
    principal: Principal,
    *,
    name: str,
    description: str,
    goals: str | None,
    planned_start: date | None,
    planned_end: date | None,
    mentor_id: int | None,
    member_ids: list[int],
) -> Project:
    student_only = _is_student_only(principal)
    if student_only and not _has_active_membership(db, principal.user.id):
        raise ApiError(ErrorCode.ACTION_FORBIDDEN, "学生需先加入项目后才能申报")

    if mentor_id is not None:
        _validate_mentor(db, mentor_id, principal.user.id)
    elif student_only:
        raise _mentor_validation_error("学生发起的项目必须指定指导教师")

    _validate_dates(planned_start, planned_end)

    project = Project(
        name=name.strip(),
        description=description.strip(),
        goals=(goals or "").strip() or None,
        stage=ProjectStage.INITIATION,
        status=ProjectStatus.DRAFT,
        owner_id=principal.user.id,
        mentor_id=mentor_id,
        planned_start=planned_start,
        planned_end=planned_end,
        public_scope=PublicScope.PROJECT,
    )
    db.add(project)
    db.flush()

    db.add(
        ProjectMember(
            project_id=project.id,
            user_id=principal.user.id,
            role_in_project=ProjectRole.LEADER,
        )
    )
    _add_members(db, project.id, principal.user.id, member_ids)
    if mentor_id is not None:
        _ensure_mentor_member(db, project.id, mentor_id)
    db.commit()
    db.refresh(project)
    return project


def _has_active_membership(db: Session, user_id: int) -> bool:
    return (
        db.execute(
            select(ProjectMember.id)
            .where(
                ProjectMember.user_id == user_id,
                ProjectMember.quit_at.is_(None),
            )
            .limit(1)
        ).first()
        is not None
    )


def _add_members(
    db: Session,
    project_id: int,
    owner_id: int,
    member_ids: list[int],
) -> None:
    unique_ids = {user_id for user_id in member_ids if user_id != owner_id}
    if not unique_ids:
        return

    users = {
        user.id
        for user in db.execute(select(User).where(User.id.in_(unique_ids))).scalars()
    }
    missing = unique_ids - users
    if missing:
        raise ApiError(
            ErrorCode.VALIDATION_ERROR,
            data={
                "errors": [
                    {
                        "field": "member_ids",
                        "message": f"用户不存在: {', '.join(str(item) for item in sorted(missing))}",
                    }
                ]
            },
        )
    db.add_all(
        [
            ProjectMember(
                project_id=project_id,
                user_id=user_id,
                role_in_project=ProjectRole.STUDENT,
            )
            for user_id in unique_ids
        ]
    )


def update_project(
    db: Session,
    principal: Principal,
    project_id: int,
    fields: dict,
) -> Project:
    project = ensure_project_visible(db, principal, project_id)
    if project.owner_id != principal.user.id:
        raise ApiError(ErrorCode.ACTION_FORBIDDEN)
    if project.status not in {ProjectStatus.DRAFT, ProjectStatus.REJECTED}:
        raise ApiError(
            ErrorCode.INVALID_STATE_TRANSITION, "仅草稿或被驳回的项目可以修改"
        )

    planned_start = fields.get("planned_start", project.planned_start)
    planned_end = fields.get("planned_end", project.planned_end)
    _validate_dates(planned_start, planned_end)

    if "mentor_id" in fields:
        mentor_id = fields["mentor_id"]
        if mentor_id is None:
            if _is_student_only(principal):
                raise _mentor_validation_error("学生发起的项目必须指定指导教师")
        else:
            _validate_mentor(db, mentor_id, principal.user.id)
            _ensure_mentor_member(db, project.id, mentor_id)

    for key in (
        "name",
        "description",
        "goals",
        "planned_start",
        "planned_end",
        "mentor_id",
    ):
        if key in fields:
            setattr(project, key, fields[key])
    db.commit()
    db.refresh(project)
    return project


def submit_project(db: Session, principal: Principal, project_id: int) -> Project:
    project = ensure_project_visible(db, principal, project_id)
    if project.status not in {ProjectStatus.DRAFT, ProjectStatus.REJECTED}:
        raise ApiError(
            ErrorCode.INVALID_STATE_TRANSITION, "仅草稿或被驳回的项目可以提交审批"
        )
    if project.owner_id != principal.user.id and project.mentor_id != principal.user.id:
        raise ApiError(ErrorCode.ACTION_FORBIDDEN)
    if project.owner_id == principal.user.id and _is_student_only(principal):
        raise ApiError(
            ErrorCode.ACTION_FORBIDDEN, "学生发起的项目需由指导教师提交审批"
        )

    project.status = ProjectStatus.PENDING
    project.stage = ProjectStage.INITIATION
    project.approved_at = None
    db.commit()
    db.refresh(project)
    return project


def list_teachers(db: Session) -> list[dict]:
    rows = db.execute(
        select(User)
        .join(UserRole, UserRole.user_id == User.id)
        .join(Role, Role.id == UserRole.role_id)
        .where(Role.code == "teacher", User.status == UserStatus.ACTIVE)
        .order_by(User.name.asc(), User.id.asc())
    ).scalars().all()
    return [
        {
            "id": user.id,
            "name": user.name,
            "account": user.account,
            "roles": load_user_roles(db, user.id),
            "status": user.status.value,
        }
        for user in rows
    ]


def review_project(
    db: Session,
    project_id: int,
    *,
    decision: str,
    comment: str | None,
) -> Project:
    project = db.get(Project, project_id)
    if project is None:
        raise ApiError(ErrorCode.NOT_FOUND_OR_DENIED)
    if project.status != ProjectStatus.PENDING:
        raise ApiError(ErrorCode.INVALID_STATE_TRANSITION, "仅待审批项目可以审批")

    if decision == "reject":
        if not (comment or "").strip():
            raise ApiError(
                ErrorCode.REQUIRED_FIELD,
                data={
                    "errors": [
                        {"field": "comment", "message": "驳回时必须填写审批意见"}
                    ]
                },
            )
        project.status = ProjectStatus.REJECTED
        project.stage = ProjectStage.INITIATION
        project.approved_at = None
        db.commit()
        db.refresh(project)
        return project

    if decision != "approve":
        raise ApiError(ErrorCode.VALIDATION_ERROR, "decision 不合法")

    try:
        ensure_project_datasets(db, project.id)
    except EngineBusyError as exc:
        raise ApiError(ErrorCode.UPSTREAM_UNAVAILABLE) from exc
    except EngineFailure as exc:
        raise_engine_api_error(exc)

    project.status = ProjectStatus.ACTIVE
    project.stage = ProjectStage.MATERIAL
    project.approved_at = datetime.utcnow()
    # W4: 审批通过后发放项目 APIKey；当前复用平台 key。
    db.commit()
    db.refresh(project)
    return project


def empty_update_fields(fields: dict) -> bool:
    return not fields


def apply_project_close(
    db: Session,
    principal: Principal,
    project_id: int,
    *,
    result_summary: str,
    package_material_ids: list[int],
    public_scope: PublicScope,
) -> Project:
    project = ensure_project_access(db, principal, project_id)
    if "principal" not in principal.roles and not is_project_teacher(
        db, principal.user.id, project_id
    ):
        raise ApiError(ErrorCode.ACTION_FORBIDDEN)
    if project.status != ProjectStatus.ACTIVE:
        raise ApiError(ErrorCode.INVALID_STATE_TRANSITION, "仅进行中的项目可以申请结项")

    summary = (result_summary or "").strip()
    if not summary:
        raise ApiError(
            ErrorCode.VALIDATION_ERROR,
            data={"errors": [{"field": "result_summary", "message": "成果摘要不能为空"}]},
        )

    pending = db.execute(
        select(ProjectClose.id).where(
            ProjectClose.project_id == project_id,
            ProjectClose.status == CloseRequestStatus.PENDING,
        ).limit(1)
    ).first()
    if pending is not None:
        raise ApiError(ErrorCode.CONFLICT, "已有待审批的结项申请")

    material_ids = sorted({int(item) for item in package_material_ids})
    if material_ids:
        found = set(
            db.execute(
                select(Material.id).where(
                    Material.project_id == project_id,
                    Material.id.in_(material_ids),
                )
            ).scalars()
        )
        missing = [item for item in material_ids if item not in found]
        if missing:
            raise ApiError(
                ErrorCode.VALIDATION_ERROR,
                data={
                    "errors": [
                        {
                            "field": "package_material_ids",
                            "message": f"材料不属于该项目或不存在：{missing}",
                        }
                    ]
                },
            )

    db.add(
        ProjectClose(
            project_id=project_id,
            applicant_id=principal.user.id,
            result_summary=summary,
            package_material_ids=material_ids or None,
            public_scope=public_scope,
            status=CloseRequestStatus.PENDING,
        )
    )
    project.status = ProjectStatus.CLOSING
    project.stage = ProjectStage.CLOSING
    project.public_scope = public_scope
    db.commit()
    db.refresh(project)
    return project


def review_project_close(
    db: Session,
    principal: Principal,
    project_id: int,
    *,
    decision: str,
) -> Project:
    project = db.get(Project, project_id)
    if project is None:
        raise ApiError(ErrorCode.NOT_FOUND_OR_DENIED)
    if project.status != ProjectStatus.CLOSING:
        raise ApiError(ErrorCode.INVALID_STATE_TRANSITION, "当前没有待审批的结项申请")

    close = db.execute(
        select(ProjectClose)
        .where(
            ProjectClose.project_id == project_id,
            ProjectClose.status == CloseRequestStatus.PENDING,
        )
        .order_by(ProjectClose.id.desc())
    ).scalars().first()
    if close is None:
        raise ApiError(ErrorCode.INVALID_STATE_TRANSITION, "当前没有待审批的结项申请")

    if decision == "approve":
        close.status = CloseRequestStatus.APPROVED
        project.status = ProjectStatus.ARCHIVED
        project.stage = ProjectStage.ARCHIVED
    elif decision == "reject":
        close.status = CloseRequestStatus.REJECTED
        project.status = ProjectStatus.ACTIVE
        project.stage = ProjectStage.MATERIAL
    else:
        raise ApiError(ErrorCode.VALIDATION_ERROR, "decision 不合法")

    close.reviewed_by = principal.user.id
    close.reviewed_at = datetime.utcnow()
    db.commit()
    db.refresh(project)
    return project
