from __future__ import annotations

from datetime import date

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.api.deps import Principal
from app.core.errors import ApiError, ErrorCode
from app.core.time_utils import isoformat_cst
from app.db.models import Milestone, Project, ProjectMember, Task, User
from app.services.access import is_project_teacher
from app.services.projects import ensure_project_visible


def _user_brief(user: User | None) -> dict | None:
    if user is None:
        return None
    return {"id": user.id, "name": user.name}


def _ensure_writable(db: Session, principal: Principal, project_id: int) -> Project:
    project = ensure_project_visible(db, principal, project_id)
    if (
        "principal" in principal.roles
        or project.owner_id == principal.user.id
        or is_project_teacher(db, principal.user.id, project_id)
    ):
        return project
    raise ApiError(ErrorCode.ACTION_FORBIDDEN)


def _ensure_user(db: Session, user_id: int, field: str) -> User:
    user = db.get(User, user_id)
    if user is None:
        raise ApiError(
            ErrorCode.VALIDATION_ERROR,
            data={"errors": [{"field": field, "message": "用户不存在"}]},
        )
    return user


def list_members(db: Session, principal: Principal, project_id: int) -> list[dict]:
    ensure_project_visible(db, principal, project_id)
    rows = db.execute(
        select(ProjectMember, User)
        .join(User, User.id == ProjectMember.user_id)
        .where(
            ProjectMember.project_id == project_id,
            ProjectMember.quit_at.is_(None),
        )
        .order_by(ProjectMember.joined_at.asc(), ProjectMember.id.asc())
    ).all()
    return [
        {
            "user_id": member.user_id,
            "name": user.name,
            "account": user.account,
            "role_in_project": member.role_in_project.value,
            "joined_at": isoformat_cst(member.joined_at),
        }
        for member, user in rows
    ]


def _milestone_payload(db: Session, milestone: Milestone) -> dict:
    owner = db.get(User, milestone.owner_id) if milestone.owner_id else None
    return {
        "id": milestone.id,
        "project_id": milestone.project_id,
        "title": milestone.title,
        "due_date": milestone.due_date.isoformat(),
        "status": milestone.status.value,
        "owner": _user_brief(owner),
    }


def list_milestones(db: Session, principal: Principal, project_id: int) -> list[dict]:
    ensure_project_visible(db, principal, project_id)
    milestones = list(
        db.execute(
            select(Milestone)
            .where(Milestone.project_id == project_id)
            .order_by(Milestone.due_date.asc(), Milestone.id.asc())
        ).scalars()
    )
    return [_milestone_payload(db, milestone) for milestone in milestones]


def create_milestone(
    db: Session,
    principal: Principal,
    project_id: int,
    *,
    title: str,
    due_date: date,
    owner_id: int | None,
) -> dict:
    _ensure_writable(db, principal, project_id)
    if owner_id is not None:
        _ensure_user(db, owner_id, "owner_id")
    milestone = Milestone(
        project_id=project_id,
        title=title.strip(),
        due_date=due_date,
        owner_id=owner_id,
    )
    db.add(milestone)
    db.commit()
    db.refresh(milestone)
    return _milestone_payload(db, milestone)


def _milestone_for_visible_project(
    db: Session, principal: Principal, milestone_id: int
) -> Milestone:
    milestone = db.get(Milestone, milestone_id)
    if milestone is None:
        raise ApiError(ErrorCode.NOT_FOUND_OR_DENIED)
    ensure_project_visible(db, principal, milestone.project_id)
    return milestone


def update_milestone(
    db: Session,
    principal: Principal,
    milestone_id: int,
    fields: dict,
) -> dict:
    milestone = _milestone_for_visible_project(db, principal, milestone_id)
    _ensure_writable(db, principal, milestone.project_id)
    if "title" in fields:
        milestone.title = fields["title"].strip()
    if "due_date" in fields:
        milestone.due_date = fields["due_date"]
    if "status" in fields:
        milestone.status = fields["status"]
    db.commit()
    db.refresh(milestone)
    return _milestone_payload(db, milestone)


def delete_milestone(db: Session, principal: Principal, milestone_id: int) -> int:
    milestone = _milestone_for_visible_project(db, principal, milestone_id)
    _ensure_writable(db, principal, milestone.project_id)
    project_id = milestone.project_id
    db.execute(delete(Task).where(Task.milestone_id == milestone.id))
    db.delete(milestone)
    db.commit()
    return project_id


def _task_payload(db: Session, task: Task) -> dict:
    owner = db.get(User, task.owner_id) if task.owner_id else None
    return {
        "id": task.id,
        "milestone_id": task.milestone_id,
        "title": task.title,
        "owner": _user_brief(owner),
        "due_date": task.due_date.isoformat() if task.due_date else None,
        "status": task.status.value,
    }


def list_tasks(db: Session, principal: Principal, milestone_id: int) -> list[dict]:
    milestone = _milestone_for_visible_project(db, principal, milestone_id)
    tasks = list(
        db.execute(
            select(Task)
            .where(Task.milestone_id == milestone.id)
            .order_by(Task.id.asc())
        ).scalars()
    )
    return [_task_payload(db, task) for task in tasks]


def create_task(
    db: Session,
    principal: Principal,
    milestone_id: int,
    *,
    title: str,
    owner_id: int | None,
    due_date: date | None,
) -> dict:
    milestone = _milestone_for_visible_project(db, principal, milestone_id)
    _ensure_writable(db, principal, milestone.project_id)
    if owner_id is not None:
        _ensure_user(db, owner_id, "owner_id")
    task = Task(
        milestone_id=milestone.id,
        title=title.strip(),
        owner_id=owner_id,
        due_date=due_date,
    )
    db.add(task)
    db.commit()
    db.refresh(task)
    return _task_payload(db, task)


def _task_for_visible_project(db: Session, principal: Principal, task_id: int) -> tuple[Task, Milestone]:
    task = db.get(Task, task_id)
    if task is None:
        raise ApiError(ErrorCode.NOT_FOUND_OR_DENIED)
    milestone = db.get(Milestone, task.milestone_id)
    if milestone is None:
        raise ApiError(ErrorCode.NOT_FOUND_OR_DENIED)
    ensure_project_visible(db, principal, milestone.project_id)
    return task, milestone


def update_task(
    db: Session,
    principal: Principal,
    task_id: int,
    fields: dict,
) -> dict:
    task, milestone = _task_for_visible_project(db, principal, task_id)
    _ensure_writable(db, principal, milestone.project_id)
    if "title" in fields:
        task.title = fields["title"].strip()
    if "owner_id" in fields:
        owner_id = fields["owner_id"]
        if owner_id is not None:
            _ensure_user(db, owner_id, "owner_id")
        task.owner_id = owner_id
    if "due_date" in fields:
        task.due_date = fields["due_date"]
    if "status" in fields:
        task.status = fields["status"]
    db.commit()
    db.refresh(task)
    return _task_payload(db, task)


def delete_task(db: Session, principal: Principal, task_id: int) -> int:
    task, milestone = _task_for_visible_project(db, principal, task_id)
    _ensure_writable(db, principal, milestone.project_id)
    project_id = milestone.project_id
    db.delete(task)
    db.commit()
    return project_id
