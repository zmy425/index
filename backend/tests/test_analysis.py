from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.db.models import User
from app.db.session import SessionLocal
from app.engine.errors import EngineFailure
from app.services import analysis as analysis_service
from tests.conftest import auth_header, login


@pytest.fixture
def user_ids(client) -> dict[str, int]:
    with SessionLocal() as db:
        teacher = db.execute(select(User).where(User.account == "teacher")).scalar_one()
        student = db.execute(select(User).where(User.account == "student")).scalar_one()
        dean = db.execute(select(User).where(User.account == "dean")).scalar_one()
        return {"teacher": teacher.id, "student": student.id, "dean": dean.id}


def _create_project(client, token: str, *, member_ids: list[int] | None = None) -> int:
    response = client.post(
        "/api/v1/projects",
        headers=auth_header(token),
        json={
            "name": f"分析项目-{uuid.uuid4().hex[:8]}",
            "description": "分析接口测试",
            "member_ids": member_ids or [],
        },
    )
    assert response.status_code == 201, response.text
    project_id = response.json()["data"]["id"]
    submitted = client.post(
        f"/api/v1/projects/{project_id}/submit",
        headers=auth_header(token),
    )
    assert submitted.status_code == 200, submitted.text
    return project_id


def _approve(client, token: str, project_id: int) -> None:
    response = client.post(
        f"/api/v1/projects/{project_id}/approval",
        headers=auth_header(token),
        json={"decision": "approve"},
    )
    assert response.status_code == 200, response.text


def _create_run(client, token: str, project_id: int, analysis_type: str) -> dict:
    response = client.post(
        f"/api/v1/projects/{project_id}/analyses",
        headers=auth_header(token),
        json={"type": analysis_type},
    )
    assert response.status_code == 202, response.text
    return response.json()["data"]


def test_create_complete_and_read_analysis(client, user_ids) -> None:
    teacher = login(client, "teacher")
    student = login(client, "student")
    dean = login(client, "dean")

    project_id = _create_project(client, teacher, member_ids=[user_ids["student"]])
    _approve(client, dean, project_id)

    created = _create_run(client, teacher, project_id, "progress")
    assert created["status"] == "queued"
    assert created["type"] == "progress"
    assert created["requester"]["id"] == user_ids["teacher"]

    # TestClient 会同步执行 BackgroundTasks，列表里应已变为 done
    listed = client.get(
        f"/api/v1/projects/{project_id}/analyses", headers=auth_header(teacher)
    )
    assert listed.status_code == 200, listed.text
    rows = listed.json()["data"]
    assert len(rows) == 1
    run = rows[0]
    assert run["status"] == "done"
    assert run["finished_at"] is not None
    assert run["created_at"].endswith("+08:00")
    result = run["result"]
    assert isinstance(result["summary"], str) and result["summary"]
    assert {item["label"] for item in result["metrics"]} >= {"里程碑完成", "任务完成率"}
    assert isinstance(result["risks"], list)

    detail = client.get(f"/api/v1/analyses/{run['id']}", headers=auth_header(dean))
    assert detail.status_code == 200
    assert detail.json()["data"]["status"] == "done"

    # 学生是成员：默认看不到教师发起的记录
    student_list = client.get(
        f"/api/v1/projects/{project_id}/analyses", headers=auth_header(student)
    )
    assert student_list.status_code == 200
    assert student_list.json()["data"] == []
    hidden = client.get(f"/api/v1/analyses/{run['id']}", headers=auth_header(student))
    assert hidden.status_code == 404
    assert hidden.json()["code"] == 40400

    # 学生自己发起：只能看到自己的，结果不含全院对比
    student_run = _create_run(client, student, project_id, "collaboration")
    own = client.get(
        f"/api/v1/projects/{project_id}/analyses", headers=auth_header(student)
    ).json()["data"]
    assert [item["id"] for item in own] == [student_run["id"]]
    student_result = own[0]["result"]
    assert "college_comparison" not in student_result
    assert "comparison" not in student_result
    assert student_result["metrics"]

    # 教师可见本项目全部记录，type 过滤只返回对应类型
    all_runs = client.get(
        f"/api/v1/projects/{project_id}/analyses", headers=auth_header(teacher)
    ).json()["data"]
    assert {item["id"] for item in all_runs} == {run["id"], student_run["id"]}
    only_progress = client.get(
        f"/api/v1/projects/{project_id}/analyses",
        headers=auth_header(teacher),
        params={"type": "progress"},
    ).json()["data"]
    assert [item["id"] for item in only_progress] == [run["id"]]


def test_analysis_types_produce_results(client, user_ids) -> None:
    teacher = login(client, "teacher")
    dean = login(client, "dean")
    project_id = _create_project(client, teacher)
    _approve(client, dean, project_id)

    for analysis_type in ("progress", "quality", "collaboration"):
        _create_run(client, teacher, project_id, analysis_type)

    rows = client.get(
        f"/api/v1/projects/{project_id}/analyses", headers=auth_header(teacher)
    ).json()["data"]
    assert len(rows) == 3
    assert all(item["status"] == "done" for item in rows)
    assert all(item["result"]["summary"] for item in rows)

    bad = client.post(
        f"/api/v1/projects/{project_id}/analyses",
        headers=auth_header(teacher),
        json={"type": "unknown"},
    )
    assert bad.status_code == 422


def test_cross_project_analysis_is_hidden(client, user_ids) -> None:
    teacher = login(client, "teacher")
    student = login(client, "student")
    dean = login(client, "dean")

    visible_id = _create_project(client, teacher, member_ids=[user_ids["student"]])
    _approve(client, dean, visible_id)
    hidden_id = _create_project(client, teacher)
    _approve(client, dean, hidden_id)
    hidden_run = _create_run(client, teacher, hidden_id, "progress")

    listing = client.get(
        f"/api/v1/projects/{hidden_id}/analyses", headers=auth_header(student)
    )
    assert listing.status_code == 404
    assert listing.json()["code"] == 40400

    detail = client.get(
        f"/api/v1/analyses/{hidden_run['id']}", headers=auth_header(student)
    )
    assert detail.status_code == 404

    forbidden = client.post(
        f"/api/v1/projects/{hidden_id}/analyses",
        headers=auth_header(student),
        json={"type": "progress"},
    )
    assert forbidden.status_code == 404


def _configure_analysis_agent(monkeypatch, engine) -> None:
    monkeypatch.setattr(
        analysis_service,
        "get_settings",
        lambda: SimpleNamespace(
            ragflow_analysis_agent_id="agent-analysis",
            ragflow_analysis_timeout_read_seconds=5,
        ),
    )
    monkeypatch.setattr(
        analysis_service, "get_retrieval_scope", lambda *args, **kwargs: (["ds1"], ["doc1"])
    )
    monkeypatch.setattr(
        analysis_service, "_ready_material_ids", lambda *args, **kwargs: ["9"]
    )
    monkeypatch.setattr(analysis_service, "get_engine_client", lambda **kwargs: engine)


def test_analysis_uses_agent_summary_when_configured(
    client, user_ids, monkeypatch
) -> None:
    teacher = login(client, "teacher")
    dean = login(client, "dean")
    project_id = _create_project(client, teacher)
    _approve(client, dean, project_id)

    captured: dict = {}

    class FakeEngine:
        def agent_chat_completion(self, agent_id, question, **kwargs):
            captured["agent_id"] = agent_id
            captured["question"] = question
            captured["inputs"] = kwargs["inputs"]
            return SimpleNamespace(answer="  智能体解读：建议尽快补齐交付物材料。  ")

    _configure_analysis_agent(monkeypatch, FakeEngine())
    _create_run(client, teacher, project_id, "progress")

    run = client.get(
        f"/api/v1/projects/{project_id}/analyses", headers=auth_header(teacher)
    ).json()["data"][0]
    result = run["result"]
    assert result["engine"] == "ragflow_agent"
    assert result["degraded"] is False
    assert result["summary"] == "智能体解读：建议尽快补齐交付物材料。"
    assert result["metrics"]
    assert captured["agent_id"] == "agent-analysis"
    assert "filter_value" in captured["inputs"]
    assert "进度与风险" in captured["question"]


def test_analysis_falls_back_to_rule_when_agent_fails(
    client, user_ids, monkeypatch
) -> None:
    teacher = login(client, "teacher")
    dean = login(client, "dean")
    project_id = _create_project(client, teacher)
    _approve(client, dean, project_id)

    class FailingEngine:
        def agent_chat_completion(self, *args, **kwargs):
            raise EngineFailure(code=105, message="engine unavailable", kind="unavailable")

    _configure_analysis_agent(monkeypatch, FailingEngine())
    _create_run(client, teacher, project_id, "quality")

    run = client.get(
        f"/api/v1/projects/{project_id}/analyses", headers=auth_header(teacher)
    ).json()["data"][0]
    result = run["result"]
    assert run["status"] == "done"
    assert result["engine"] == "rule"
    assert result["degraded"] is True
    assert result["summary"]
    assert result["metrics"]
