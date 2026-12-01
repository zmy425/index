from __future__ import annotations

from datetime import date
from typing import Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from app.api.deps import CurrentPrincipal, DbSession, require_function
from app.core.errors import ApiError, ErrorCode
from app.core.responses import envelope
from app.services.projects import (
    create_project,
    ensure_project_visible,
    list_projects,
    project_payload,
    review_project,
    update_rejected_project,
)

router = APIRouter(tags=["project"])


class ProjectCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    description: str = Field(min_length=1, max_length=2000)
    goals: str | None = Field(default=None, max_length=2000)
    planned_start: date | None = None
    planned_end: date | None = None
    member_ids: list[int] = Field(default_factory=list, max_length=100)


class ProjectUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    description: str | None = Field(default=None, min_length=1, max_length=2000)
    goals: str | None = Field(default=None, max_length=2000)
    planned_start: date | None = None
    planned_end: date | None = None


class ApprovalRequest(BaseModel):
    decision: Literal["approve", "reject"]
    comment: str | None = Field(default=None, max_length=1000)


def _validation(field: str, message: str) -> ApiError:
    return ApiError(
        ErrorCode.VALIDATION_ERROR,
        data={"errors": [{"field": field, "message": message}]},
    )


@router.get("/projects")
def list_project_items(
    db: DbSession,
    principal: CurrentPrincipal,
    page: int = 1,
    page_size: int = 20,
    stage: str | None = None,
    status: str | None = None,
    keyword: str | None = None,
) -> dict:
    return envelope(
        list_projects(
            db,
            principal,
            page=page,
            page_size=page_size,
            stage=stage,
            status=status,
            keyword=keyword,
        )
    )


@router.post("/projects", status_code=201)
def create_project_item(
    body: ProjectCreateRequest,
    request: Request,
    db: DbSession,
    principal=require_function("project.create"),
) -> dict:
    project = create_project(
        db,
        principal,
        name=body.name,
        description=body.description,
        goals=body.goals,
        planned_start=body.planned_start,
        planned_end=body.planned_end,
        member_ids=body.member_ids,
    )
    request.state.audit_target_type = "project"
    request.state.audit_target_id = str(project.id)
    request.state.audit_scope = f"project:{project.id}"
    request.state.audit_action = "project.create"
    return envelope(project_payload(db, project, principal.user.id))


@router.get("/projects/{project_id}")
def get_project_item(
    project_id: int,
    db: DbSession,
    principal: CurrentPrincipal,
) -> dict:
    project = ensure_project_visible(db, principal, project_id)
    return envelope(project_payload(db, project, principal.user.id))


@router.patch("/projects/{project_id}")
def update_project_item(
    project_id: int,
    body: ProjectUpdateRequest,
    request: Request,
    db: DbSession,
    principal: CurrentPrincipal,
) -> dict:
    fields = body.model_dump(exclude_unset=True)
    if not fields:
        raise _validation("body", "至少提供一个待修改字段")

    for key in ("name", "description"):
        if key in fields and not (fields[key] or "").strip():
            raise _validation(key, "不能为空")
    if "goals" in fields:
        fields["goals"] = (fields["goals"] or "").strip() or None

    project = update_rejected_project(db, principal, project_id, fields)
    request.state.audit_target_type = "project"
    request.state.audit_target_id = str(project.id)
    request.state.audit_scope = f"project:{project.id}"
    request.state.audit_action = "project.resubmit"
    return envelope(project_payload(db, project, principal.user.id))


@router.post("/projects/{project_id}/approval")
def approve_project_item(
    project_id: int,
    body: ApprovalRequest,
    request: Request,
    db: DbSession,
    principal=require_function("project.approve"),
) -> dict:
    project = review_project(
        db,
        project_id,
        decision=body.decision,
        comment=body.comment,
    )
    request.state.audit_target_type = "project"
    request.state.audit_target_id = str(project.id)
    request.state.audit_scope = f"project:{project.id}"
    request.state.audit_action = f"project.approval.{body.decision}"
    return envelope(project_payload(db, project, principal.user.id))
