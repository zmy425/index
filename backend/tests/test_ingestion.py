from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from app.core.errors import ApiError, ErrorCode
from app.db.enums import (
    Classification,
    MaterialType,
    ParseStatus,
    ProjectRole,
    ProjectStage,
    ProjectStatus,
)
from app.db.models import DatasetMap, Material, Project, ProjectMember, User
from app.db.session import SessionLocal
from app.engine.errors import EngineBusyError, EngineFailure
from app.engine.factory import get_engine_client, shared_mock_client
from app.engine.mock import MockRagFlowClient
from app.engine.models import DatasetInfo, DocumentInfo
from app.services.ingestion import (
    can_reparse,
    ingest_material,
    refresh_parse_status,
    reparse_material,
)
from tests.conftest import auth_header, login


class FakeEngine:
    def __init__(self) -> None:
        self.datasets: dict[str, DatasetInfo] = {}
        self.documents: dict[str, DocumentInfo] = {}
        self.upload_calls = 0
        self.parse_calls = 0
        self.busy_parse = False
        self.upload_failure: EngineFailure | None = None
        self.parse_failure: EngineFailure | None = None
        self.get_failure: EngineFailure | None = None
        self.dataset_failure: EngineFailure | None = None
        self.doc_status = ParseStatus.PARSING
        self.doc_progress = 0.42
        self.doc_error: str | None = None
        self.keyword_configures: list[str] = []
        self.metadata_calls: list[dict] = []
        self.metadata_failure: EngineFailure | None = None

    def list_datasets(self, *, page=1, page_size=30, name=None, dataset_id=None):
        if self.dataset_failure is not None:
            raise self.dataset_failure
        items = list(self.datasets.values())
        if name is not None:
            items = [item for item in items if item.name == name]
        if dataset_id is not None:
            items = [item for item in items if item.id == dataset_id]
        return items

    def get_dataset(self, dataset_id):
        if self.dataset_failure is not None:
            raise self.dataset_failure
        return self.datasets.get(dataset_id)

    def create_dataset(self, name, *, language="Chinese", parser_id=None, embedding_model=None, **kwargs):
        dataset = DatasetInfo(
            id=uuid.uuid4().hex, name=name, embedding_model=embedding_model or ""
        )
        self.datasets[dataset.id] = dataset
        return dataset

    def configure_keyword_only(self, dataset_id):
        self.keyword_configures.append(dataset_id)
        return {}

    def upload_document(self, dataset_id, filename, content, *, content_type=None):
        if self.upload_failure is not None:
            raise self.upload_failure
        self.upload_calls += 1
        document = DocumentInfo(
            id=uuid.uuid4().hex,
            dataset_id=dataset_id,
            name=filename,
            size=len(content),
            status=ParseStatus.UPLOADED,
            raw_status="UNSTART",
        )
        self.documents[document.id] = document
        return document

    def parse_documents(self, dataset_id, document_ids):
        self.parse_calls += 1
        if self.busy_parse:
            raise EngineBusyError()
        if self.parse_failure is not None:
            raise self.parse_failure
        for document_id in document_ids:
            document = self.documents[document_id]
            document.status = self.doc_status
            document.progress = self.doc_progress
            document.error_message = self.doc_error

    def get_document(self, dataset_id, document_id):
        if self.get_failure is not None:
            raise self.get_failure
        return self.documents.get(document_id)

    def update_document_metadata(self, dataset_id, document_id, meta_fields):
        if self.metadata_failure is not None:
            raise self.metadata_failure
        self.metadata_calls.append(
            {
                "dataset_id": dataset_id,
                "document_id": document_id,
                "meta_fields": dict(meta_fields),
            }
        )
        document = self.documents.get(document_id)
        if document is not None:
            document.raw["meta_fields"] = dict(meta_fields)


def _seed_material(**overrides) -> int:
    with SessionLocal() as db:
        teacher = db.execute(select(User).where(User.account == "teacher")).scalar_one()
        project = Project(
            name=f"W3 入库-{uuid.uuid4().hex[:8]}",
            description="ingestion",
            stage=ProjectStage.MATERIAL,
            status=ProjectStatus.ACTIVE,
            owner_id=teacher.id,
        )
        db.add(project)
        db.flush()
        db.add(
            ProjectMember(
                project_id=project.id,
                user_id=teacher.id,
                role_in_project=ProjectRole.TEACHER,
            )
        )
        material = Material(
            project_id=project.id,
            type=MaterialType.REQUIREMENT,
            classification=Classification.PROJECT,
            title="需求文档",
            uploader_id=teacher.id,
            storage_key=f"w3/{uuid.uuid4().hex}.md",
            filename="requirement.md",
            size=5,
            mime_type="text/markdown",
        )
        for key, value in overrides.items():
            setattr(material, key, value)
        db.add(material)
        db.commit()
        return material.id


def _loaded(material_id: int):
    db = SessionLocal()
    return db, db.get(Material, material_id)


def test_engine_factory_reuses_mock_singleton() -> None:
    assert get_engine_client() is shared_mock_client()
    assert get_engine_client() is get_engine_client()


def test_ingest_against_real_mock_adapter(client) -> None:
    material_id = _seed_material()
    engine = MockRagFlowClient()
    db, material = _loaded(material_id)
    try:
        ingest_material(db, material, b"line one\n\nline two", client=engine)
        snapshot = refresh_parse_status(db, material, client=engine)
        assert snapshot.material.parse_status == ParseStatus.READY
        assert snapshot.progress == 100
    finally:
        db.close()


def test_ingest_creates_three_datasets_then_ready(client) -> None:
    material_id = _seed_material()
    fake = FakeEngine()
    db, material = _loaded(material_id)
    try:
        snapshot = ingest_material(db, material, b"hello", client=fake)
        assert snapshot.material.parse_status == ParseStatus.PARSING
        assert snapshot.material.ragflow_doc_id
        assert snapshot.material.dataset_id

        rows = list(
            db.execute(select(DatasetMap).where(DatasetMap.project_id == material.project_id)).scalars()
        )
        assert {row.classification for row in rows} == {
            Classification.PUBLIC,
            Classification.PROJECT,
            Classification.RESTRICTED,
        }
        assert len(fake.datasets) == 3
        expected_dataset = next(
            row.ragflow_dataset_id
            for row in rows
            if row.classification == Classification.PROJECT
        )
        assert material.dataset_id == expected_dataset

        document = fake.documents[material.ragflow_doc_id]
        document.status = ParseStatus.READY
        document.progress = 1.0
        snapshot = refresh_parse_status(db, material, client=fake)
        assert snapshot.material.parse_status == ParseStatus.READY
        assert snapshot.progress == 100
        assert snapshot.material.parse_error is None
    finally:
        db.close()


def test_ingest_second_call_does_not_reupload_or_duplicate_mapping(client) -> None:
    material_id = _seed_material()
    fake = FakeEngine()
    db, material = _loaded(material_id)
    try:
        ingest_material(db, material, b"hello", client=fake)
        ingest_material(db, material, b"hello", client=fake)
        assert fake.upload_calls == 1
        rows = list(
            db.execute(select(DatasetMap).where(DatasetMap.project_id == material.project_id)).scalars()
        )
        assert len(rows) == 3
    finally:
        db.close()


def test_ingest_passes_configured_embedding_model(client, monkeypatch) -> None:
    from types import SimpleNamespace

    material_id = _seed_material()
    fake = FakeEngine()
    monkeypatch.setattr(
        "app.engine.datasets.get_settings",
        lambda: SimpleNamespace(
            ragflow_default_parser="general",
            ragflow_embedding_mode="auto",
            ragflow_embedding_model="probe-embedding@test",
        ),
    )
    db, material = _loaded(material_id)
    try:
        ingest_material(db, material, b"hello", client=fake)
        assert {dataset.embedding_model for dataset in fake.datasets.values()} == {
            "probe-embedding@test"
        }
    finally:
        db.close()


def test_ingest_replaces_stale_engine_mappings(client) -> None:
    material_id = _seed_material()
    fake = FakeEngine()
    db, material = _loaded(material_id)
    try:
        for classification in Classification:
            db.add(
                DatasetMap(
                    project_id=material.project_id,
                    classification=classification,
                    ragflow_dataset_id=f"stale-{classification.value}",
                )
            )
        db.commit()

        ingest_material(db, material, b"hello", client=fake)

        rows = list(
            db.execute(select(DatasetMap).where(DatasetMap.project_id == material.project_id)).scalars()
        )
        assert len(rows) == 3
        assert {row.ragflow_dataset_id for row in rows} == set(fake.datasets)
        assert not any(row.ragflow_dataset_id.startswith("stale-") for row in rows)
    finally:
        db.close()


def test_ingest_busy_keeps_parsing_and_reports_106(client) -> None:
    material_id = _seed_material()
    fake = FakeEngine()
    fake.busy_parse = True
    db, material = _loaded(material_id)
    try:
        snapshot = ingest_material(db, material, b"hello", client=fake)
        assert snapshot.engine_code == 106
        assert material.parse_status == ParseStatus.PARSING
        assert material.parse_error is None
    finally:
        db.close()


def test_ingest_auth_failure_degrades_without_marking_failed(client) -> None:
    material_id = _seed_material()
    fake = FakeEngine()
    fake.parse_failure = EngineFailure(code=109, message="invalid api key")
    db, material = _loaded(material_id)
    try:
        with pytest.raises(ApiError) as exc:
            ingest_material(db, material, b"hello", client=fake)
        assert exc.value.code == ErrorCode.UPSTREAM_UNAVAILABLE
        assert exc.value.http_status == 503
        assert material.parse_status == ParseStatus.PARSING
        assert material.ragflow_doc_id
        assert material.parse_error
    finally:
        db.close()


def test_ingest_upload_auth_failure_keeps_uploaded_without_doc(client) -> None:
    material_id = _seed_material()
    fake = FakeEngine()
    fake.upload_failure = EngineFailure(code=109, message="invalid api key")
    db, material = _loaded(material_id)
    try:
        with pytest.raises(ApiError) as exc:
            ingest_material(db, material, b"hello", client=fake)
        assert exc.value.code == ErrorCode.UPSTREAM_UNAVAILABLE
        assert material.parse_status == ParseStatus.UPLOADED
        assert material.ragflow_doc_id is None
        assert not can_reparse(material)
    finally:
        db.close()


def test_ingest_dataset_creation_failure_degrades_without_partial_mapping(client) -> None:
    material_id = _seed_material()
    fake = FakeEngine()
    fake.dataset_failure = EngineFailure(code=105, message="connection error")
    db, material = _loaded(material_id)
    try:
        with pytest.raises(ApiError) as exc:
            ingest_material(db, material, b"hello", client=fake)
        assert exc.value.code == ErrorCode.UPSTREAM_UNAVAILABLE
        assert material.parse_status == ParseStatus.UPLOADED
        assert material.ragflow_doc_id is None
        rows = list(
            db.execute(select(DatasetMap).where(DatasetMap.project_id == material.project_id)).scalars()
        )
        assert rows == []
    finally:
        db.close()


def test_ingest_request_failure_marks_failed(client) -> None:
    material_id = _seed_material()
    fake = FakeEngine()
    fake.parse_failure = EngineFailure(code=102, message="invalid document")
    db, material = _loaded(material_id)
    try:
        with pytest.raises(ApiError) as exc:
            ingest_material(db, material, b"hello", client=fake)
        assert exc.value.code == ErrorCode.UPSTREAM_ERROR
        assert material.parse_status == ParseStatus.FAILED
        assert material.parse_error == "invalid document"
    finally:
        db.close()


def test_refresh_maps_engine_failed_and_progress(client) -> None:
    material_id = _seed_material()
    fake = FakeEngine()
    fake.doc_status = ParseStatus.FAILED
    fake.doc_error = "parser crashed"
    db, material = _loaded(material_id)
    try:
        ingest_material(db, material, b"hello", client=fake)
        snapshot = refresh_parse_status(db, material, client=fake)
        assert snapshot.material.parse_status == ParseStatus.FAILED
        assert snapshot.progress == 0
        assert snapshot.material.parse_error == "parser crashed"
        assert can_reparse(material)
    finally:
        db.close()


def test_refresh_auth_failure_keeps_state_and_degrades(client) -> None:
    material_id = _seed_material(
        parse_status=ParseStatus.PARSING,
        ragflow_doc_id="doc-1",
        dataset_id="ds-1",
    )
    fake = FakeEngine()
    fake.get_failure = EngineFailure(code=109, message="invalid api key")
    db, material = _loaded(material_id)
    try:
        with pytest.raises(ApiError) as exc:
            refresh_parse_status(db, material, client=fake)
        assert exc.value.code == ErrorCode.UPSTREAM_UNAVAILABLE
        assert material.parse_status == ParseStatus.PARSING
    finally:
        db.close()


def test_reparse_guards_and_retry_limit(client) -> None:
    material_id = _seed_material(
        parse_status=ParseStatus.PARSING,
        ragflow_doc_id="doc-1",
        dataset_id="ds-1",
    )
    fake = FakeEngine()
    db, material = _loaded(material_id)
    try:
        snapshot = reparse_material(db, material, client=fake)
        assert snapshot.engine_code == 106
        assert material.retry_count == 0
        assert fake.parse_calls == 0

        material.parse_status = ParseStatus.READY
        db.commit()
        with pytest.raises(ApiError) as exc:
            reparse_material(db, material, client=fake)
        assert exc.value.code == ErrorCode.INVALID_STATE_TRANSITION

        material.parse_status = ParseStatus.FAILED
        material.retry_count = 3
        db.commit()
        with pytest.raises(ApiError) as exc:
            reparse_material(db, material, client=fake)
        assert exc.value.code == ErrorCode.MATERIAL_NOT_READY
    finally:
        db.close()


def test_reparse_without_doc_id_rejected(client) -> None:
    material_id = _seed_material(parse_status=ParseStatus.FAILED)
    db, material = _loaded(material_id)
    try:
        with pytest.raises(ApiError) as exc:
            reparse_material(db, material, client=FakeEngine())
        assert exc.value.code == ErrorCode.INVALID_STATE_TRANSITION
    finally:
        db.close()


def test_reparse_failed_increments_and_triggers(client) -> None:
    material_id = _seed_material(
        parse_status=ParseStatus.FAILED,
        ragflow_doc_id="doc-1",
        dataset_id="ds-1",
    )
    fake = FakeEngine()
    fake.documents["doc-1"] = DocumentInfo(
        id="doc-1", dataset_id="ds-1", name="requirement.md"
    )
    db, material = _loaded(material_id)
    try:
        snapshot = reparse_material(db, material, client=fake)
        assert snapshot.material.parse_status == ParseStatus.PARSING
        assert material.retry_count == 1
        assert fake.parse_calls == 1
    finally:
        db.close()


@pytest.fixture
def api_data(client) -> dict[str, int]:
    with SessionLocal() as db:
        teacher = db.execute(select(User).where(User.account == "teacher")).scalar_one()
        student = db.execute(select(User).where(User.account == "student")).scalar_one()
        project = Project(
            name=f"W3 API-{uuid.uuid4().hex[:8]}",
            description="parse api",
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
        public_material = Material(
            project_id=project.id,
            type=MaterialType.DELIVERABLE,
            classification=Classification.PUBLIC,
            title="公开交付物",
            uploader_id=teacher.id,
            storage_key="w3/api-public.md",
            filename="public.md",
            size=5,
            parse_status=ParseStatus.PARSING,
            ragflow_doc_id="doc-public",
            dataset_id="ds-project",
        )
        restricted_material = Material(
            project_id=project.id,
            type=MaterialType.PROCESS,
            classification=Classification.RESTRICTED,
            title="内部过程材料",
            uploader_id=teacher.id,
            storage_key="w3/api-restricted.md",
            filename="restricted.md",
            size=5,
            parse_status=ParseStatus.FAILED,
            ragflow_doc_id="doc-restricted",
            dataset_id="ds-project",
        )
        db.add_all([public_material, restricted_material])
        db.commit()
        return {
            "project_id": project.id,
            "public_id": public_material.id,
            "restricted_id": restricted_material.id,
        }


def _fake_for_api(monkeypatch) -> FakeEngine:
    fake = FakeEngine()
    fake.documents["doc-public"] = DocumentInfo(
        id="doc-public",
        dataset_id="ds-project",
        name="public.md",
        status=ParseStatus.READY,
        progress=1.0,
    )
    fake.documents["doc-restricted"] = DocumentInfo(
        id="doc-restricted",
        dataset_id="ds-project",
        name="restricted.md",
        status=ParseStatus.PARSING,
        progress=0.5,
    )
    monkeypatch.setattr("app.services.ingestion.get_engine_client", lambda **kwargs: fake)
    return fake


def test_parse_status_respects_visibility(client, api_data, monkeypatch) -> None:
    _fake_for_api(monkeypatch)

    student = login(client, "student")
    visible = client.get(
        f"/api/v1/materials/{api_data['public_id']}/parse-status",
        headers=auth_header(student),
    )
    assert visible.status_code == 200
    payload = visible.json()["data"]
    assert payload["parse_status"] == "searchable"
    assert payload["progress"] == 100
    assert payload["can_reparse"] is False

    hidden = client.get(
        f"/api/v1/materials/{api_data['restricted_id']}/parse-status",
        headers=auth_header(student),
    )
    assert hidden.status_code == 404
    assert hidden.json()["code"] == 40400

    dean = login(client, "dean")
    assert (
        client.get(
            f"/api/v1/materials/{api_data['public_id']}/parse-status",
            headers=auth_header(dean),
        ).status_code
        == 200
    )
    assert (
        client.get(
            f"/api/v1/materials/{api_data['restricted_id']}/parse-status",
            headers=auth_header(dean),
        ).status_code
        == 404
    )


def test_reparse_action_scope_and_state(client, api_data, monkeypatch) -> None:
    _fake_for_api(monkeypatch)

    student = login(client, "student")
    denied = client.post(
        f"/api/v1/materials/{api_data['public_id']}/reparse",
        headers=auth_header(student),
    )
    assert denied.status_code == 404
    assert denied.json()["code"] == 40400

    dean = login(client, "dean")
    forbidden = client.post(
        f"/api/v1/materials/{api_data['public_id']}/reparse",
        headers=auth_header(dean),
    )
    assert forbidden.status_code == 403
    assert forbidden.json()["code"] == 40300

    teacher = login(client, "teacher")
    accepted = client.post(
        f"/api/v1/materials/{api_data['restricted_id']}/reparse",
        headers=auth_header(teacher),
    )
    assert accepted.status_code == 202
    payload = accepted.json()["data"]
    assert payload["parse_status"] == "parsing"
    assert payload["retry_count"] == 1
    assert payload["engine_code"] is None

    again = client.post(
        f"/api/v1/materials/{api_data['restricted_id']}/reparse",
        headers=auth_header(teacher),
    )
    assert again.status_code == 202
    assert again.json()["data"]["engine_code"] == 106