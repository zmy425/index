from __future__ import annotations

import json

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from app.api.deps import CurrentPrincipal, DbSession, require_function
from app.core.responses import envelope
from app.db.enums import JoinRequestStatus, ProjectRole
from app.services.members import (
    create_invite,
    join_project,
    list_join_requests,
    remove_member,
    review_join_request,
    update_member_role,
)

router = APIRouter(tags=["member"])


class MemberRoleRequest(BaseModel):
    role_in_project: ProjectRole


class InviteCreateRequest(BaseModel):
    max_uses: int = Field(default=10, ge=1, le=100)
    expires_in_hours: int = Field(default=72, ge=1, le=168)


class JoinProjectRequest(BaseModel):
    invite_code: str = Field(min_length=6, max_length=32)


class JoinReviewRequest(BaseModel):
    approve: bool
    role_in_project: ProjectRole


@router.patch("/projects/{project_id}/members/{user_id}")
def update_member_role_item(
    project_id: int,
    user_id: int,
    body: MemberRoleRequest,
    request: Request,
    db: DbSession,
    principal=require_function("member:manage"),
) -> dict:
    member, previous = update_member_role(
        db, principal, project_id, user_id, body.role_in_project
    )
    request.state.audit_action = "project.member.update"
    request.state.audit_target_type = "user"
    request.state.audit_target_id = str(user_id)
    request.state.audit_scope = f"project:{project_id}"
    request.state.audit_detail = json.dumps(
        {"role_before": previous, "role_after": member["role_in_project"]},
        ensure_ascii=False,
    )
    return envelope(member)


@router.delete("/projects/{project_id}/members/{user_id}", status_code=204)
def remove_member_item(
    project_id: int,
    user_id: int,
    request: Request,
    db: DbSession,
    principal: CurrentPrincipal,
) -> None:
    previous = remove_member(db, principal, project_id, user_id)
    request.state.audit_action = "project.member.remove"
    request.state.audit_target_type = "user"
    request.state.audit_target_id = str(user_id)
    request.state.audit_scope = f"project:{project_id}"
    request.state.audit_detail = json.dumps({"role_before": previous}, ensure_ascii=False)


@router.post("/projects/{project_id}/invites", status_code=201)
def create_invite_item(
    project_id: int,
    body: InviteCreateRequest,
    request: Request,
    db: DbSession,
    principal=require_function("member:manage"),
) -> dict:
    invite = create_invite(
        db,
        principal,
        project_id,
        max_uses=body.max_uses,
        expires_in_hours=body.expires_in_hours,
    )
    request.state.audit_action = "project.invite.create"
    request.state.audit_target_type = "project"
    request.state.audit_target_id = str(project_id)
    request.state.audit_scope = f"project:{project_id}"
    request.state.audit_detail = json.dumps(
        {"max_uses": body.max_uses, "expires_in_hours": body.expires_in_hours},
        ensure_ascii=False,
    )
    return envelope(invite)


@router.post("/projects/join", status_code=201)
def join_project_item(
    body: JoinProjectRequest,
    request: Request,
    db: DbSession,
    principal: CurrentPrincipal,
) -> dict:
    item, project_id = join_project(db, principal, invite_code=body.invite_code)
    request.state.audit_action = "project.join.apply"
    request.state.audit_target_type = "project"
    request.state.audit_target_id = str(project_id)
    request.state.audit_scope = f"project:{project_id}"
    return envelope(item)


@router.get("/projects/{project_id}/join-requests")
def list_join_requests_item(
    project_id: int,
    db: DbSession,
    status: JoinRequestStatus = JoinRequestStatus.PENDING,
    principal=require_function("member:manage"),
) -> dict:
    return envelope(list_join_requests(db, principal, project_id, status=status))


@router.post("/projects/{project_id}/join-requests/{request_id}/review")
def review_join_request_item(
    project_id: int,
    request_id: int,
    body: JoinReviewRequest,
    request: Request,
    db: DbSession,
    principal=require_function("member:manage"),
) -> dict:
    item, status = review_join_request(
        db,
        principal,
        project_id,
        request_id,
        approve=body.approve,
        role=body.role_in_project,
    )
    request.state.audit_action = "project.join.review"
    request.state.audit_target_type = "join_request"
    request.state.audit_target_id = str(request_id)
    request.state.audit_scope = f"project:{project_id}"
    request.state.audit_detail = json.dumps(
        {"approve": body.approve, "role_in_project": body.role_in_project.value, "status": status},
        ensure_ascii=False,
    )
    return envelope(item)
