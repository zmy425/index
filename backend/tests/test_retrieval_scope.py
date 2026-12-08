from __future__ import annotations

import uuid

from sqlalchemy import select

from app.db.enums import (
    Classification,
    MaterialType,
    ParseStatus,
    ProjectStage,
    ProjectStatus,
)
from app.db.models import DatasetMap, Material, Project, User
from app.db.session import SessionLocal
from app.services import retrieval_scope


def _seed_project() -> tuple[int, int]:
    with SessionLocal() as db:
        teacher = db.execute(select(User).where(User.account == "teacher")).scalar_one()
        project = Project(
            name=f"scope-{uuid.uuid4().hex[:8]}",
            description="retrieval scope",
            stage=ProjectStage.MATERIAL,
            status=ProjectStatus.ACTIVE,
            owner_id=teacher.id,
        )
        db.add(project)
        db.flush()
        db.add(
            DatasetMap(
                project_id=project.id,
                classification=Classification.PROJECT,
                ragflow_dataset_id=f"scope-ds-{project.id}",
            )
        )
        db.add(
            Material(
                project_id=project.id,
                type=MaterialType.REQUIREMENT,
                classification=Classification.PROJECT,
                title="范围材料",
                uploader_id=teacher.id,
                storage_key=f"scope/{project.id}.md",
                filename="scope.md",
                size=3,
                parse_status=ParseStatus.READY,
                ragflow_doc_id=f"scope-doc-{project.id}",
                dataset_id=f"scope-ds-{project.id}",
            )
        )
        db.commit()
        return project.id, teacher.id


def _patch_redis(monkeypatch, store: dict, version: list[int], json_calls: dict) -> None:
    monkeypatch.setattr(retrieval_scope, "get_authz_version", lambda pid: version[0])
    monkeypatch.setattr(retrieval_scope, "get_json", lambda key: store.get(key))
    monkeypatch.setattr(
        retrieval_scope,
        "set_json",
        lambda key, payload, ttl: (store.__setitem__(key, payload), json_calls.__setitem__("sets", json_calls["sets"] + 1)),
    )


def test_scope_cache_hits_and_invalidates_on_role_or_version(client, monkeypatch) -> None:
    project_id, user_id = _seed_project()
    store: dict = {}
    version = [0]
    json_calls = {"sets": 0}
    computed = {"datasets": 0, "docs": 0}

    def fake_datasets(db, pid):
        computed["datasets"] += 1
        return ["ds-live"]

    def fake_docs(db, *, project_id, roles, user_id):
        computed["docs"] += 1
        return ["doc-live"]

    _patch_redis(monkeypatch, store, version, json_calls)
    monkeypatch.setattr(retrieval_scope, "resolve_dataset_ids", fake_datasets)
    monkeypatch.setattr(retrieval_scope, "visible_document_ids", fake_docs)

    key = retrieval_scope._cache_key(project_id, user_id)
    with SessionLocal() as db:
        first = retrieval_scope.get_retrieval_scope(
            db, project_id=project_id, user_id=user_id, roles=["teacher"]
        )
        second = retrieval_scope.get_retrieval_scope(
            db, project_id=project_id, user_id=user_id, roles=["teacher"]
        )
    assert first == second == (["ds-live"], ["doc-live"])
    assert computed == {"datasets": 1, "docs": 1}
    assert store[key]["v"] == 0
    assert json_calls["sets"] == 1

    # 角色变化（撤权）不依赖版本号也应立即回源
    with SessionLocal() as db:
        retrieval_scope.get_retrieval_scope(
            db, project_id=project_id, user_id=user_id, roles=["student"]
        )
    assert computed["datasets"] == 2

    # 版本号 bump 后旧缓存失效
    version[0] = 1
    with SessionLocal() as db:
        retrieval_scope.get_retrieval_scope(
            db, project_id=project_id, user_id=user_id, roles=["student"]
        )
    assert computed["datasets"] == 3
    assert store[key]["v"] == 1


def test_scope_falls_back_to_db_when_redis_unavailable(client, monkeypatch) -> None:
    project_id, user_id = _seed_project()
    computed = {"datasets": 0, "docs": 0}

    def fake_datasets(db, pid):
        computed["datasets"] += 1
        return []

    def fake_docs(db, *, project_id, roles, user_id):
        computed["docs"] += 1
        return []

    monkeypatch.setattr(retrieval_scope, "get_authz_version", lambda pid: None)
    monkeypatch.setattr(retrieval_scope, "get_json", lambda key: None)
    monkeypatch.setattr(retrieval_scope, "set_json", lambda key, payload, ttl: None)
    monkeypatch.setattr(retrieval_scope, "resolve_dataset_ids", fake_datasets)
    monkeypatch.setattr(retrieval_scope, "visible_document_ids", fake_docs)

    with SessionLocal() as db:
        for _ in range(2):
            result = retrieval_scope.get_retrieval_scope(
                db, project_id=project_id, user_id=user_id, roles=["teacher"]
            )
            assert result == ([], [])
    assert computed["datasets"] == 2
