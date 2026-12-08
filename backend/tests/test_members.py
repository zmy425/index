from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.db.enums import ProjectStatus
from app.db.models import AuditLog, JoinRequest, Project, ProjectInvite, User
from app.db.session import SessionLocal
from tests.conftest import auth_header, login


def _user_id(account: str) -> int:
    with SessionLocal() as db:
        return db.execute(select(User.id).where(User.account == account)).scalar_one()


def _project_setup(client, *, with_student: bool = True) -> dict:
    teacher_token = login(client, "teacher")
    dean_token = login(client, "dean")
    student_token = login(client, "student")
    student_id = _user_id("student")
    teacher_id = _user_id("teacher")

    response = client.post(
        "/api/v1/projects",
        headers=auth_header(teacher_token),
        json={
            "name": f"成员管理-{uuid.uuid4().hex[:8]}",
            "description": "member flow",
            "member_ids": [student_id] if with_student else [],
        },
    )
    assert response.status_code == 201, response.text
    project_id = response.json()["data"]["id"]
    return {
        "project_id": project_id,
        "teacher_token": teacher_token,
        "dean_token": dean_token,
        "student_token": student_token,
        "teacher_id": teacher_id,
        "student_id": student_id,
    }


def _invite(client, ctx: dict, **body) -> str:
    payload = {"max_uses": 2, "expires_in_hours": 24}
    payload.update(body)
    response = client.post(
        f"/api/v1/projects/{ctx['project_id']}/invites",
        headers=auth_header(ctx["teacher_token"]),
        json=payload,
    )
    assert response.status_code == 201, response.text
    return response.json()["data"]["code"]


def test_invite_join_and_approve_flow(client) -> None:
    ctx = _project_setup(client, with_student=False)
    code = _invite(client, ctx)

    response = client.post(
        "/api/v1/projects/join",
        headers=auth_header(ctx["student_token"]),
        json={"invite_code": code},
    )
    assert response.status_code == 201, response.text
    request_id = response.json()["data"]["id"]
    assert response.json()["data"]["status"] == "pending"

    duplicate = client.post(
        "/api/v1/projects/join",
        headers=auth_header(ctx["student_token"]),
        json={"invite_code": code},
    )
    assert duplicate.status_code == 409

    pending = client.get(
        f"/api/v1/projects/{ctx['project_id']}/join-requests",
        headers=auth_header(ctx["teacher_token"]),
    )
    assert pending.status_code == 200, pending.text
    items = pending.json()["data"]
    assert [item["user"]["id"] for item in items] == [ctx["student_id"]]

    review = client.post(
        f"/api/v1/projects/{ctx['project_id']}/join-requests/{request_id}/review",
        headers=auth_header(ctx["teacher_token"]),
        json={"approve": True, "role_in_project": "student"},
    )
    assert review.status_code == 200, review.text
    assert review.json()["data"]["status"] == "approved"

    members = client.get(
        f"/api/v1/projects/{ctx['project_id']}/members",
        headers=auth_header(ctx["teacher_token"]),
    )
    assert members.status_code == 200
    assert ctx["student_id"] in [item["user_id"] for item in members.json()["data"]]

    with SessionLocal() as db:
        actions = set(db.execute(select(AuditLog.action)).scalars())
        assert {"project.invite.create", "project.join.apply", "project.join.review"} <= actions
        invite = db.execute(
            select(ProjectInvite).where(ProjectInvite.code == code)
        ).scalar_one()
        assert invite.used_count == 1


def test_rejected_request_cannot_be_reviewed_twice(client) -> None:
    ctx = _project_setup(client, with_student=False)
    code = _invite(client, ctx)
    joined = client.post(
        "/api/v1/projects/join",
        headers=auth_header(ctx["student_token"]),
        json={"invite_code": code},
    )
    request_id = joined.json()["data"]["id"]

    first = client.post(
        f"/api/v1/projects/{ctx['project_id']}/join-requests/{request_id}/review",
        headers=auth_header(ctx["teacher_token"]),
        json={"approve": False, "role_in_project": "student"},
    )
    assert first.status_code == 200
    assert first.json()["data"]["status"] == "rejected"

    second = client.post(
        f"/api/v1/projects/{ctx['project_id']}/join-requests/{request_id}/review",
        headers=auth_header(ctx["teacher_token"]),
        json={"approve": True, "role_in_project": "student"},
    )
    assert second.status_code == 409

    with SessionLocal() as db:
        assert db.execute(
            select(JoinRequest.status).where(JoinRequest.id == request_id)
        ).scalar_one().value == "rejected"


def test_invite_invalid_and_expired(client) -> None:
    ctx = _project_setup(client, with_student=False)

    invalid = client.post(
        "/api/v1/projects/join",
        headers=auth_header(ctx["student_token"]),
        json={"invite_code": "NOTA123456"},
    )
    assert invalid.status_code == 404

    code = _invite(client, ctx)
    with SessionLocal() as db:
        invite = db.execute(select(ProjectInvite).where(ProjectInvite.code == code)).scalar_one()
        invite.expires_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=1)
        db.commit()

    expired = client.post(
        "/api/v1/projects/join",
        headers=auth_header(ctx["student_token"]),
        json={"invite_code": code},
    )
    assert expired.status_code == 409


def test_remove_member_permissions(client) -> None:
    ctx = _project_setup(client)

    owner = client.delete(
        f"/api/v1/projects/{ctx['project_id']}/members/{ctx['teacher_id']}",
        headers=auth_header(ctx["teacher_token"]),
    )
    assert owner.status_code == 403

    removed = client.delete(
        f"/api/v1/projects/{ctx['project_id']}/members/{ctx['student_id']}",
        headers=auth_header(ctx["teacher_token"]),
    )
    assert removed.status_code == 204

    members = client.get(
        f"/api/v1/projects/{ctx['project_id']}/members",
        headers=auth_header(ctx["teacher_token"]),
    )
    assert ctx["student_id"] not in [item["user_id"] for item in members.json()["data"]]

    again = client.delete(
        f"/api/v1/projects/{ctx['project_id']}/members/{ctx['student_id']}",
        headers=auth_header(ctx["teacher_token"]),
    )
    assert again.status_code == 404

    with SessionLocal() as db:
        assert "project.member.remove" in set(db.execute(select(AuditLog.action)).scalars())


def test_teacher_limited_role_changes(client) -> None:
    ctx = _project_setup(client)
    url = f"/api/v1/projects/{ctx['project_id']}/members/{ctx['student_id']}"

    promote = client.patch(
        url,
        headers=auth_header(ctx["teacher_token"]),
        json={"role_in_project": "teacher"},
    )
    assert promote.status_code == 403

    leader = client.patch(
        url,
        headers=auth_header(ctx["dean_token"]),
        json={"role_in_project": "leader"},
    )
    assert leader.status_code == 422

    updated = client.patch(
        url,
        headers=auth_header(ctx["dean_token"]),
        json={"role_in_project": "teacher"},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["data"]["role_in_project"] == "teacher"

    remove_teacher = client.delete(
        url,
        headers=auth_header(ctx["teacher_token"]),
    )
    assert remove_teacher.status_code == 403


def test_student_cannot_manage_members(client) -> None:
    ctx = _project_setup(client)
    headers = auth_header(ctx["student_token"])

    assert client.get(
        f"/api/v1/projects/{ctx['project_id']}/join-requests", headers=headers
    ).status_code == 403
    assert client.post(
        f"/api/v1/projects/{ctx['project_id']}/invites",
        headers=headers,
        json={"max_uses": 1, "expires_in_hours": 1},
    ).status_code == 403
    assert client.patch(
        f"/api/v1/projects/{ctx['project_id']}/members/{ctx['student_id']}",
        headers=headers,
        json={"role_in_project": "student"},
    ).status_code == 403


def test_cannot_join_archived_project(client) -> None:
    ctx = _project_setup(client, with_student=False)
    code = _invite(client, ctx)
    with SessionLocal() as db:
        project = db.get(Project, ctx["project_id"])
        project.status = ProjectStatus.ARCHIVED
        db.commit()

    response = client.post(
        "/api/v1/projects/join",
        headers=auth_header(ctx["student_token"]),
        json={"invite_code": code},
    )
    assert response.status_code == 409
