from __future__ import annotations

import uuid
from datetime import datetime

import pytest
from sqlalchemy import select

from app.core.security import hash_password
from app.db.enums import ProjectRole
from app.db.models import ProjectMember, Role, User, UserRole
from app.db.session import SessionLocal
from tests.conftest import auth_header, login


@pytest.fixture
def project_users(client) -> dict[str, int]:
    with SessionLocal() as db:
        teacher = db.execute(select(User).where(User.account == "teacher")).scalar_one()
        student = db.execute(select(User).where(User.account == "student")).scalar_one()
        dean = db.execute(select(User).where(User.account == "dean")).scalar_one()
        return {"teacher": teacher.id, "student": student.id, "dean": dean.id}


def _create_project(client, token: str, *, member_ids: list[int] | None = None) -> dict:
    response = client.post(
        "/api/v1/projects",
        headers=auth_header(token),
        json={
            "name": f"里程碑项目-{uuid.uuid4().hex[:8]}",
            "description": "里程碑与任务测试",
            "member_ids": member_ids or [],
        },
    )
    assert response.status_code == 201, response.text
    project = response.json()["data"]
    submitted = client.post(
        f"/api/v1/projects/{project['id']}/submit",
        headers=auth_header(token),
    )
    assert submitted.status_code == 200, submitted.text
    return project


def _approve(client, token: str, project_id: int) -> None:
    response = client.post(
        f"/api/v1/projects/{project_id}/approval",
        headers=auth_header(token),
        json={"decision": "approve"},
    )
    assert response.status_code == 200, response.text


def _create_milestone(client, token: str, project_id: int, title: str = "需求确认") -> dict:
    response = client.post(
        f"/api/v1/projects/{project_id}/milestones",
        headers=auth_header(token),
        json={"title": title, "due_date": "2026-12-20"},
    )
    assert response.status_code == 201, response.text
    return response.json()["data"]


def _create_task(client, token: str, milestone_id: int, title: str = "输出需求规格") -> dict:
    response = client.post(
        f"/api/v1/milestones/{milestone_id}/tasks",
        headers=auth_header(token),
        json={"title": title, "due_date": "2026-12-18"},
    )
    assert response.status_code == 201, response.text
    return response.json()["data"]


def test_members_milestones_tasks_crud_and_permissions(client, project_users) -> None:
    teacher = login(client, "teacher")
    student = login(client, "student")
    dean = login(client, "dean")

    project = _create_project(client, teacher, member_ids=[project_users["student"]])
    project_id = project["id"]
    _approve(client, dean, project_id)

    members = client.get(
        f"/api/v1/projects/{project_id}/members", headers=auth_header(student)
    )
    assert members.status_code == 200, members.text
    member_rows = members.json()["data"]
    assert {row["user_id"] for row in member_rows} == {
        project_users["teacher"],
        project_users["student"],
    }
    roles = {row["user_id"]: row["role_in_project"] for row in member_rows}
    assert roles[project_users["teacher"]] == "leader"
    assert roles[project_users["student"]] == "student"
    assert all(row["joined_at"].endswith("+08:00") for row in member_rows)

    empty = client.get(
        f"/api/v1/projects/{project_id}/milestones", headers=auth_header(teacher)
    )
    assert empty.status_code == 200
    assert empty.json()["data"] == []

    milestone = _create_milestone(client, teacher, project_id)
    assert milestone["project_id"] == project_id
    assert milestone["status"] == "planned"
    assert milestone["due_date"] == "2026-12-20"

    task = _create_task(client, teacher, milestone["id"])
    assert task["milestone_id"] == milestone["id"]
    assert task["status"] == "todo"

    student_tasks = client.get(
        f"/api/v1/milestones/{milestone['id']}/tasks", headers=auth_header(student)
    )
    assert student_tasks.status_code == 200
    assert [row["id"] for row in student_tasks.json()["data"]] == [task["id"]]

    student_write = client.post(
        f"/api/v1/projects/{project_id}/milestones",
        headers=auth_header(student),
        json={"title": "越权里程碑", "due_date": "2026-12-21"},
    )
    assert student_write.status_code == 403
    assert student_write.json()["code"] == 40300

    student_task_write = client.patch(
        f"/api/v1/tasks/{task['id']}",
        headers=auth_header(student),
        json={"status": "done"},
    )
    assert student_task_write.status_code == 403

    updated_task = client.patch(
        f"/api/v1/tasks/{task['id']}",
        headers=auth_header(teacher),
        json={"status": "doing"},
    )
    assert updated_task.status_code == 200, updated_task.text
    assert updated_task.json()["data"]["status"] == "doing"

    updated_milestone = client.patch(
        f"/api/v1/milestones/{milestone['id']}",
        headers=auth_header(dean),
        json={"status": "in_progress"},
    )
    assert updated_milestone.status_code == 200, updated_milestone.text
    assert updated_milestone.json()["data"]["status"] == "in_progress"

    deleted_task = client.delete(
        f"/api/v1/tasks/{task['id']}", headers=auth_header(teacher)
    )
    assert deleted_task.status_code == 204
    remaining = client.get(
        f"/api/v1/milestones/{milestone['id']}/tasks", headers=auth_header(teacher)
    )
    assert remaining.json()["data"] == []

    deleted_milestone = client.delete(
        f"/api/v1/milestones/{milestone['id']}", headers=auth_header(dean)
    )
    assert deleted_milestone.status_code == 204
    assert (
        client.get(
            f"/api/v1/projects/{project_id}/milestones", headers=auth_header(teacher)
        ).json()["data"]
        == []
    )


def test_cross_project_resources_are_hidden(client, project_users) -> None:
    teacher = login(client, "teacher")
    student = login(client, "student")
    dean = login(client, "dean")

    visible = _create_project(client, teacher, member_ids=[project_users["student"]])
    _approve(client, dean, visible["id"])
    hidden = _create_project(client, teacher)
    _approve(client, dean, hidden["id"])
    hidden_milestone = _create_milestone(client, teacher, hidden["id"])
    hidden_task = _create_task(client, teacher, hidden_milestone["id"])

    assert (
        client.get(
            f"/api/v1/projects/{hidden['id']}/milestones", headers=auth_header(student)
        ).status_code
        == 404
    )
    assert (
        client.get(
            f"/api/v1/milestones/{hidden_milestone['id']}/tasks",
            headers=auth_header(student),
        ).status_code
        == 404
    )
    assert (
        client.patch(
            f"/api/v1/tasks/{hidden_task['id']}",
            headers=auth_header(student),
            json={"status": "done"},
        ).status_code
        == 404
    )
    assert (
        client.delete(
            f"/api/v1/milestones/{hidden_milestone['id']}",
            headers=auth_header(student),
        ).status_code
        == 404
    )


def test_quitted_member_is_not_listed(client, project_users) -> None:
    teacher = login(client, "teacher")
    student = login(client, "student")
    dean = login(client, "dean")

    project = _create_project(client, teacher, member_ids=[project_users["student"]])
    _approve(client, dean, project["id"])

    with SessionLocal() as db:
        membership = db.execute(
            select(ProjectMember).where(
                ProjectMember.project_id == project["id"],
                ProjectMember.user_id == project_users["student"],
            )
        ).scalar_one()
        membership.quit_at = datetime.utcnow()
        db.commit()

    rows = client.get(
        f"/api/v1/projects/{project['id']}/members", headers=auth_header(teacher)
    ).json()["data"]
    assert project_users["student"] not in {row["user_id"] for row in rows}


def test_project_teacher_can_manage_planning(client, project_users) -> None:
    teacher = login(client, "teacher")
    dean = login(client, "dean")
    account = f"teacher2-{uuid.uuid4().hex[:6]}"
    password = "Passw0rd!"
    with SessionLocal() as db:
        user = User(name="项目教师", account=account, pwd_hash=hash_password(password))
        role = db.execute(select(Role).where(Role.code == "teacher")).scalar_one()
        db.add(user)
        db.flush()
        db.add(UserRole(user_id=user.id, role_id=role.id))
        db.commit()
        second_teacher_id = user.id

    project = _create_project(client, teacher, member_ids=[second_teacher_id])
    _approve(client, dean, project["id"])
    with SessionLocal() as db:
        membership = db.execute(
            select(ProjectMember).where(
                ProjectMember.project_id == project["id"],
                ProjectMember.user_id == second_teacher_id,
            )
        ).scalar_one()
        membership.role_in_project = ProjectRole.TEACHER
        db.commit()

    second_teacher = login(client, account, password)
    response = client.post(
        f"/api/v1/projects/{project['id']}/milestones",
        headers=auth_header(second_teacher),
        json={"title": "项目教师里程碑", "due_date": "2026-12-25"},
    )
    assert response.status_code == 201, response.text
