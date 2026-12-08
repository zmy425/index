from __future__ import annotations

import json
from datetime import date
from typing import Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from app.api.deps import CurrentPrincipal, DbSession, require_function
from app.core.errors import ApiError, ErrorCode
from app.core.responses import envelope
from app.db.enums import PublicScope
from app.services.projects import (
    apply_project_close,
    create_project,
    ensure_project_visible,
    list_projects,
    list_teachers,
    project_payload,
    review_project,
    review_project_close,
    submit_project,
    update_project,
)

router = APIRouter(tags=["project"])


class ProjectCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    description: str = Field(min_length=1, max_length=2000)
    goals: str | None = Field(default=None, max_length=2000)
    planned_start: date | None = None
    planned_end: date | None = None
    mentor_id: int | None = None
    member_ids: list[int] = Field(default_factory=list, max_length=100)


class ProjectUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    description: str | None = Field(default=None, min_length=1, max_length=2000)
    goals: str | None = Field(default=None, max_length=2000)
    planned_start: date | None = None
    planned_end: date | None = None
    mentor_id: int | None = None


class ApprovalRequest(BaseModel):
    decision: Literal["approve", "reject"]
    comment: str | None = Field(default=None, max_length=1000)


class CloseApplyRequest(BaseModel):
    result_summary: str = Field(min_length=1, max_length=5000)
    package_material_ids: list[int] = Field(default_factory=list)
    public_scope: PublicScope = PublicScope.PROJECT


class CloseApprovalRequest(BaseModel):
    decision: Literal["approve", "reject"]
    comment: str | None = Field(default=None, max_length=1000)


def _validation(field: str, message: str) -> ApiError:
    return ApiError(
        ErrorCode.VALIDATION_ERROR,
        data={"errors": [{"field": field, "message": message}]},
    )


@router.get("/teachers")
def list_teacher_options(
    db: DbSession,
    principal: CurrentPrincipal,
) -> dict:
    return envelope(list_teachers(db))


@router.get("/projects")
def list_project_items(
    db: DbSession,
    principal: CurrentPrincipal,
    page: int = 1,
    page_size: int = 10,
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
    principal=require_function("project:create"),
) -> dict:
    project = create_project(
        db,
        principal,
        name=body.name,
        description=body.description,
        goals=body.goals,
        planned_start=body.planned_start,
        planned_end=body.planned_end,
        mentor_id=body.mentor_id,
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

    project = update_project(db, principal, project_id, fields)
    request.state.audit_target_type = "project"
    request.state.audit_target_id = str(project.id)
    request.state.audit_scope = f"project:{project.id}"
    request.state.audit_action = "project.update"
    return envelope(project_payload(db, project, principal.user.id))


@router.post("/projects/{project_id}/submit")
def submit_project_item(
    project_id: int,
    request: Request,
    db: DbSession,
    principal=require_function("project:submit"),
) -> dict:
    project = submit_project(db, principal, project_id)
    request.state.audit_target_type = "project"
    request.state.audit_target_id = str(project.id)
    request.state.audit_scope = f"project:{project.id}"
    request.state.audit_action = "project.submit"
    return envelope(project_payload(db, project, principal.user.id))


@router.post("/projects/{project_id}/approval")
def approve_project_item(
    project_id: int,
    body: ApprovalRequest,
    request: Request,
    db: DbSession,
    principal=require_function("project:approve"),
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
    request.state.audit_action = "project.approval"
    request.state.audit_detail = json.dumps(
        {"decision": body.decision, "comment": body.comment},
        ensure_ascii=False,
    )
    return envelope(project_payload(db, project, principal.user.id))


@router.post("/projects/{project_id}/close-apply")
def apply_project_close_item(
    project_id: int,
    body: CloseApplyRequest,
    request: Request,
    db: DbSession,
    principal=require_function("project:archive"),
) -> dict:
    project = apply_project_close(
        db,
        principal,
        project_id,
        result_summary=body.result_summary,
        package_material_ids=body.package_material_ids,
        public_scope=body.public_scope,
    )
    request.state.audit_action = "project.close.apply"
    request.state.audit_target_type = "project"
    request.state.audit_target_id = str(project.id)
    request.state.audit_scope = f"project:{project.id}"
    request.state.audit_detail = json.dumps(
        {
            "package_material_ids": body.package_material_ids,
            "public_scope": body.public_scope.value,
        },
        ensure_ascii=False,
    )
    return envelope(project_payload(db, project, principal.user.id))


@router.post("/projects/{project_id}/close-approval")
def review_project_close_item(
    project_id: int,
    body: CloseApprovalRequest,
    request: Request,
    db: DbSession,
    principal=require_function("project:approve"),
) -> dict:
    project = review_project_close(
        db,
        principal,
        project_id,
        decision=body.decision,
    )
    request.state.audit_action = "project.close.approval"
    request.state.audit_target_type = "project"
    request.state.audit_target_id = str(project.id)
    request.state.audit_scope = f"project:{project.id}"
    request.state.audit_detail = json.dumps(
        {"decision": body.decision, "comment": body.comment},
        ensure_ascii=False,
    )
    return envelope(project_payload(db, project, principal.user.id))
