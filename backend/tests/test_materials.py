from __future__ import annotations

import uuid
from urllib.parse import urlparse

import pytest
from sqlalchemy import select

from app.db.enums import ProjectRole, ProjectStage, ProjectStatus
from app.db.models import Material, Project, ProjectMember, User
from app.db.session import SessionLocal
from app.engine.factory import shared_mock_client
from tests.conftest import auth_header, login


@pytest.fixture
def material_project(client) -> dict[str, int]:
    with SessionLocal() as db:
        teacher = db.execute(select(User).where(User.account == "teacher")).scalar_one()
        student = db.execute(select(User).where(User.account == "student")).scalar_one()
        project = Project(
            name=f"P0 材料-{uuid.uuid4().hex[:8]}",
            description="material",
            stage=ProjectStage.MATERIAL,
            status=ProjectStatus.ACTIVE,
            owner_id=teacher.id,
        )
        db.add(project)
        db.flush()
        db.add_all(
            [
                ProjectMember(
                    project_id=project.id,
                    user_id=teacher.id,
                    role_in_project=ProjectRole.TEACHER,
                ),
                ProjectMember(
                    project_id=project.id,
                    user_id=student.id,
                    role_in_project=ProjectRole.STUDENT,
                ),
            ]
        )
        db.commit()
        return {
            "project_id": project.id,
            "project_name": project.name,
            "teacher_id": teacher.id,
            "student_id": student.id,
        }


def _upload(
    client,
    token: str,
    project_id: int,
    *,
    material_type: str,
    title: str,
    filename: str,
    content: bytes = b"material content\n\nsecond paragraph",
    classification: str | None = None,
    reason: str | None = None,
    idempotency_key: str | None = None,
):
    data = {"type": material_type, "title": title}
    if classification:
        data["classification"] = classification
    if reason:
        data["reason"] = reason
    headers = auth_header(token)
    if idempotency_key:
        headers["Idempotency-Key"] = idempotency_key
    return client.post(
        f"/api/v1/projects/{project_id}/materials",
        headers=headers,
        data=data,
        files={"file": (filename, content, "text/plain")},
    )


def _upload_version(client, token: str, material_id: int, *, filename: str, content: bytes):
    return client.post(
        f"/api/v1/materials/{material_id}/versions",
        headers=auth_header(token),
        files={"file": (filename, content, "text/plain")},
    )


def _refresh(client, token: str, material_id: int) -> dict:
    response = client.get(
        f"/api/v1/materials/{material_id}/parse-status",
        headers=auth_header(token),
    )
    assert response.status_code == 200, response.text
    return response.json()["data"]


def _titles(client, token: str, project_id: int) -> list[str]:
    response = client.get(
        f"/api/v1/projects/{project_id}/materials",
        headers=auth_header(token),
    )
    assert response.status_code == 200, response.text
    return [item["title"] for item in response.json()["data"]["items"]]


def test_upload_parse_list_download_and_readiness(client, material_project) -> None:
    teacher = login(client, "teacher")
    student = login(client, "student")
    project_id = material_project["project_id"]

    uploaded = _upload(
        client,
        teacher,
        project_id,
        material_type="requirement",
        title="需求说明",
        filename="requirement.txt",
    )
    assert uploaded.status_code == 201, uploaded.text
    material = uploaded.json()["data"]
    assert material["parse_status"] == "uploaded"
    assert material["classification"] == "project"
    assert material["uploader"]["id"] == material_project["teacher_id"]

    status = _refresh(client, teacher, material["id"])
    assert status["parse_status"] == "searchable"

    assert "需求说明" in _titles(client, teacher, project_id)
    assert "需求说明" in _titles(client, student, project_id)

    detail = client.get(
        f"/api/v1/materials/{material['id']}",
        headers=auth_header(student),
    )
    assert detail.status_code == 200
    assert detail.json()["data"]["filename"] == "requirement.txt"

    download = client.get(
        f"/api/v1/materials/{material['id']}/download",
        headers=auth_header(student),
    )
    assert download.status_code == 200, download.text
    url = download.json()["data"]["url"]
    assert download.json()["data"]["expires_at"]
    file_response = client.get(urlparse(url).path)
    assert file_response.status_code == 200
    assert file_response.content == b"material content\n\nsecond paragraph"
    assert file_response.headers["content-disposition"].startswith("attachment;")

    # 预览：inline=1 只对浏览器可渲染的格式生效
    inline_response = client.get(f"{urlparse(url).path}?inline=1")
    assert inline_response.status_code == 200
    assert inline_response.headers["content-disposition"].startswith("inline;")
    assert inline_response.headers["content-type"].startswith("text/plain")

    readiness = client.get(
        f"/api/v1/projects/{project_id}/readiness",
        headers=auth_header(teacher),
    )
    assert readiness.status_code == 200
    data = readiness.json()["data"]
    assert data["ready_count"] == 1
    assert data["missing_count"] == 3
    assert "minutes" in data["missing_types"]


def test_material_visibility_by_role_and_classification(client, material_project) -> None:
    teacher = login(client, "teacher")
    student = login(client, "student")
    dean = login(client, "dean")
    project_id = material_project["project_id"]

    teacher_restricted = _upload(
        client,
        teacher,
        project_id,
        material_type="process",
        title="教师过程材料",
        filename="teacher-process.txt",
    )
    assert teacher_restricted.status_code == 201
    assert teacher_restricted.json()["data"]["classification"] == "restricted"

    student_restricted = _upload(
        client,
        student,
        project_id,
        material_type="process",
        title="学生草稿",
        filename="student-process.txt",
    )
    assert student_restricted.status_code == 201
    assert student_restricted.json()["data"]["classification"] == "restricted"

    teacher_titles = _titles(client, teacher, project_id)
    assert "教师过程材料" in teacher_titles
    assert "学生草稿" in teacher_titles

    student_titles = _titles(client, student, project_id)
    assert "教师过程材料" not in student_titles
    assert "学生草稿" in student_titles

    dean_titles = _titles(client, dean, project_id)
    assert "教师过程材料" not in dean_titles
    assert "学生草稿" not in dean_titles

    hidden = client.get(
        f"/api/v1/materials/{teacher_restricted.json()['data']['id']}",
        headers=auth_header(student),
    )
    assert hidden.status_code == 404
    assert hidden.json()["code"] == 40400


def test_student_cannot_escalate_upload_classification(client, material_project) -> None:
    student = login(client, "student")
    response = _upload(
        client,
        student,
        material_project["project_id"],
        material_type="requirement",
        title="学生上调密级",
        filename="student-escalate.txt",
        classification="restricted",
        reason="学生尝试上调",
    )
    assert response.status_code == 403
    assert response.json()["code"] == 40300


def test_upload_rejects_unknown_extension(client, material_project) -> None:
    teacher = login(client, "teacher")
    response = _upload(
        client,
        teacher,
        material_project["project_id"],
        material_type="requirement",
        title="可执行文件",
        filename="payload.exe",
    )
    assert response.status_code == 422
    assert response.json()["code"] == 42200


def test_upload_writes_engine_metadata_and_syncs_classification(
    client, material_project
) -> None:
    teacher = login(client, "teacher")
    student = login(client, "student")
    project_id = material_project["project_id"]

    uploaded = _upload(
        client,
        student,
        project_id,
        material_type="requirement",
        title="需求元数据",
        filename="metadata-requirement.txt",
    )
    assert uploaded.status_code == 201
    material_id = uploaded.json()["data"]["id"]

    with SessionLocal() as db:
        material = db.get(Material, material_id)
        assert material is not None
        doc_id = material.ragflow_doc_id
        assert doc_id

    engine = shared_mock_client()
    meta = engine.documents[doc_id].raw["meta_fields"]
    assert meta == {
        "owner_id": str(material_project["student_id"]),
        "classification": "project",
        "project_id": str(project_id),
        "material_id": str(material_id),
        "material_type": "requirement",
        "version_no": "1",
    }

    adjusted = client.patch(
        f"/api/v1/materials/{material_id}/classification",
        headers=auth_header(teacher),
        json={"classification": "restricted", "reason": "含答辩细节"},
    )
    assert adjusted.status_code == 200, adjusted.text
    assert engine.documents[doc_id].raw["meta_fields"]["classification"] == "restricted"


def test_material_version_replaces_current(client, material_project) -> None:
    teacher = login(client, "teacher")
    project_id = material_project["project_id"]

    uploaded = _upload(
        client,
        teacher,
        project_id,
        material_type="deliverable",
        title="结项报告",
        filename="report-v1.txt",
        content=b"version one",
    )
    material_id = uploaded.json()["data"]["id"]
    _refresh(client, teacher, material_id)

    version = _upload_version(
        client,
        teacher,
        material_id,
        filename="report-v2.txt",
        content=b"version two",
    )
    assert version.status_code == 201, version.text
    assert version.json()["data"]["version_no"] == 2
    assert version.json()["data"]["is_current"] is True

    versions = client.get(
        f"/api/v1/materials/{material_id}/versions",
        headers=auth_header(teacher),
    )
    assert versions.status_code == 200
    items = versions.json()["data"]
    assert [item["version_no"] for item in items] == [2, 1]
    assert items[0]["is_current"] is True
    assert items[1]["is_current"] is False

    old_download = client.get(
        f"/api/v1/materials/{material_id}/download?version_no=1",
        headers=auth_header(teacher),
    )
    assert old_download.status_code == 200
    old_file = client.get(urlparse(old_download.json()["data"]["url"]).path)
    assert old_file.content == b"version one"

    current = client.get(
        f"/api/v1/materials/{material_id}/download",
        headers=auth_header(teacher),
    )
    current_file = client.get(urlparse(current.json()["data"]["url"]).path)
    assert current_file.content == b"version two"


def test_upload_idempotency_key_returns_same_material(client, material_project) -> None:
    teacher = login(client, "teacher")
    project_id = material_project["project_id"]
    key = f"idem-{uuid.uuid4().hex}"

    first = _upload(
        client,
        teacher,
        project_id,
        material_type="minutes",
        title="会议纪要",
        filename="minutes.txt",
        idempotency_key=key,
    )
    second = _upload(
        client,
        teacher,
        project_id,
        material_type="minutes",
        title="会议纪要",
        filename="minutes.txt",
        idempotency_key=key,
    )
    assert first.status_code == 201
    assert second.status_code == 201
    assert first.json()["data"]["id"] == second.json()["data"]["id"]
    assert _titles(client, teacher, project_id).count("会议纪要") == 1


def test_readiness_all_types_when_ready(client, material_project) -> None:
    teacher = login(client, "teacher")
    project_id = material_project["project_id"]
    for material_type, title in (
        ("requirement", "需求"),
        ("minutes", "纪要"),
        ("process", "过程"),
        ("deliverable", "成果"),
    ):
        uploaded = _upload(
            client,
            teacher,
            project_id,
            material_type=material_type,
            title=title,
            filename=f"{material_type}.txt",
        )
        assert uploaded.status_code == 201, uploaded.text
        _refresh(client, teacher, uploaded.json()["data"]["id"])

    readiness = client.get(
        f"/api/v1/projects/{project_id}/readiness",
        headers=auth_header(teacher),
    )
    data = readiness.json()["data"]
    assert data["ready_count"] == 4
    assert data["missing_count"] == 0
    assert all(item["state"] == "ok" for item in data["items"])


def test_list_materials_across_projects(client, material_project) -> None:
    teacher = login(client, "teacher")
    student = login(client, "student")
    dean = login(client, "dean")
    project_id = material_project["project_id"]
    suffix = uuid.uuid4().hex[:6]

    requirement_title = f"聚合需求-{suffix}"
    teacher_restricted_title = f"聚合教师受限-{suffix}"
    student_restricted_title = f"聚合学生受限-{suffix}"

    for token, material_type, title, filename in (
        (teacher, "requirement", requirement_title, "aggregate-requirement.txt"),
        (teacher, "process", teacher_restricted_title, "aggregate-teacher.txt"),
        (student, "process", student_restricted_title, "aggregate-student.txt"),
    ):
        response = _upload(
            client,
            token,
            project_id,
            material_type=material_type,
            title=title,
            filename=filename,
        )
        assert response.status_code == 201, response.text

    def aggregate(token: str, query: str = "") -> dict:
        response = client.get(
            f"/api/v1/materials?project_id={project_id}&page_size=100{query}",
            headers=auth_header(token),
        )
        assert response.status_code == 200, response.text
        return response.json()["data"]

    teacher_data = aggregate(teacher)
    teacher_titles = [item["title"] for item in teacher_data["items"]]
    assert requirement_title in teacher_titles
    assert teacher_restricted_title in teacher_titles
    assert student_restricted_title in teacher_titles
    assert all(item["project_name"] == material_project["project_name"] for item in teacher_data["items"])

    student_titles = [item["title"] for item in aggregate(student)["items"]]
    assert requirement_title in student_titles
    assert teacher_restricted_title not in student_titles
    assert student_restricted_title in student_titles

    dean_titles = [item["title"] for item in aggregate(dean)["items"]]
    assert requirement_title in dean_titles
    assert teacher_restricted_title not in dean_titles
    assert student_restricted_title not in dean_titles

    keyword_data = aggregate(teacher, f"&keyword={requirement_title}")
    assert [item["title"] for item in keyword_data["items"]] == [requirement_title]

    current_status = next(
        item["parse_status"]
        for item in teacher_data["items"]
        if item["title"] == requirement_title
    )
    status_data = aggregate(teacher, f"&parse_status={current_status}")
    assert status_data["items"]
    assert all(item["parse_status"] == current_status for item in status_data["items"])


def test_repair_mojibake_filename() -> None:
    from app.services.storage import _safe_filename

    gbk_bytes = "PRD要点与实施规划.md".encode("gbk")
    mojibake = gbk_bytes.decode("latin-1")
    assert mojibake != "PRD要点与实施规划.md"
    assert _safe_filename(mojibake) == "PRD要点与实施规划.md"

    utf8_as_latin1 = "需求说明书.docx".encode("utf-8").decode("latin-1")
    assert _safe_filename(utf8_as_latin1) == "需求说明书.docx"

    assert _safe_filename("需求说明书.docx") == "需求说明书.docx"
    assert _safe_filename("resume.pdf") == "resume.pdf"
