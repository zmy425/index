from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from app.api.deps import CurrentPrincipal, DbSession
from app.core.errors import ApiError, ErrorCode
from app.core.responses import envelope
from app.db.enums import MilestoneStatus, TaskStatus
from app.services.planning import (
    create_milestone,
    create_task,
    delete_milestone,
    delete_task,
    list_members,
    list_milestones,
    list_tasks,
    update_milestone,
    update_task,
)

router = APIRouter(tags=["planning"])


class MilestoneCreateRequest(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    due_date: date
    owner_id: int | None = None


class MilestoneUpdateRequest(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    due_date: date | None = None
    status: MilestoneStatus | None = None


class TaskCreateRequest(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    owner_id: int | None = None
    due_date: date | None = None


class TaskUpdateRequest(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    owner_id: int | None = None
    due_date: date | None = None
    status: TaskStatus | None = None


def _non_empty(fields: dict, field: str) -> None:
    value = fields.get(field)
    if value is not None and not value.strip():
        raise ApiError(
            ErrorCode.VALIDATION_ERROR,
            data={"errors": [{"field": field, "message": "不能为空"}]},
        )


def _require_fields(fields: dict) -> dict:
    if not fields:
        raise ApiError(ErrorCode.VALIDATION_ERROR, "至少提供一个待修改字段")
    _non_empty(fields, "title")
    return fields


@router.get("/projects/{project_id}/members")
def list_project_members(
    project_id: int,
    db: DbSession,
    principal: CurrentPrincipal,
) -> dict:
    return envelope(list_members(db, principal, project_id))


@router.get("/projects/{project_id}/milestones")
def list_project_milestones(
    project_id: int,
    db: DbSession,
    principal: CurrentPrincipal,
) -> dict:
    return envelope(list_milestones(db, principal, project_id))


@router.post("/projects/{project_id}/milestones", status_code=201)
def create_project_milestone(
    project_id: int,
    body: MilestoneCreateRequest,
    request: Request,
    db: DbSession,
    principal: CurrentPrincipal,
) -> dict:
    _non_empty(body.model_dump(), "title")
    payload = create_milestone(
        db,
        principal,
        project_id,
        title=body.title,
        due_date=body.due_date,
        owner_id=body.owner_id,
    )
    request.state.audit_action = "milestone.create"
    request.state.audit_target_type = "milestone"
    request.state.audit_target_id = str(payload["id"])
    request.state.audit_scope = f"project:{project_id}"
    return envelope(payload)


@router.patch("/milestones/{milestone_id}")
def update_milestone_item(
    milestone_id: int,
    body: MilestoneUpdateRequest,
    request: Request,
    db: DbSession,
    principal: CurrentPrincipal,
) -> dict:
    fields = _require_fields(body.model_dump(exclude_unset=True))
    payload = update_milestone(db, principal, milestone_id, fields)
    request.state.audit_action = "milestone.update"
    request.state.audit_target_type = "milestone"
    request.state.audit_target_id = str(milestone_id)
    request.state.audit_scope = f"project:{payload['project_id']}"
    return envelope(payload)


@router.delete("/milestones/{milestone_id}", status_code=204)
def delete_milestone_item(
    milestone_id: int,
    request: Request,
    db: DbSession,
    principal: CurrentPrincipal,
) -> None:
    project_id = delete_milestone(db, principal, milestone_id)
    request.state.audit_action = "milestone.delete"
    request.state.audit_target_type = "milestone"
    request.state.audit_target_id = str(milestone_id)
    request.state.audit_scope = f"project:{project_id}"


@router.get("/milestones/{milestone_id}/tasks")
def list_milestone_tasks(
    milestone_id: int,
    db: DbSession,
    principal: CurrentPrincipal,
) -> dict:
    return envelope(list_tasks(db, principal, milestone_id))


@router.post("/milestones/{milestone_id}/tasks", status_code=201)
def create_milestone_task(
    milestone_id: int,
    body: TaskCreateRequest,
    request: Request,
    db: DbSession,
    principal: CurrentPrincipal,
) -> dict:
    _non_empty(body.model_dump(), "title")
    payload = create_task(
        db,
        principal,
        milestone_id,
        title=body.title,
        owner_id=body.owner_id,
        due_date=body.due_date,
    )
    request.state.audit_action = "task.create"
    request.state.audit_target_type = "task"
    request.state.audit_target_id = str(payload["id"])
    return envelope(payload)


@router.patch("/tasks/{task_id}")
def update_task_item(
    task_id: int,
    body: TaskUpdateRequest,
    request: Request,
    db: DbSession,
    principal: CurrentPrincipal,
) -> dict:
    fields = _require_fields(body.model_dump(exclude_unset=True))
    payload = update_task(db, principal, task_id, fields)
    request.state.audit_action = "task.update"
    request.state.audit_target_type = "task"
    request.state.audit_target_id = str(task_id)
    return envelope(payload)


@router.delete("/tasks/{task_id}", status_code=204)
def delete_task_item(
    task_id: int,
    request: Request,
    db: DbSession,
    principal: CurrentPrincipal,
) -> None:
    project_id = delete_task(db, principal, task_id)
    request.state.audit_action = "task.delete"
    request.state.audit_target_type = "task"
    request.state.audit_target_id = str(task_id)
    request.state.audit_scope = f"project:{project_id}"
