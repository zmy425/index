from __future__ import annotations

import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

import app.db.models  # noqa: F401
from sqlalchemy import inspect, text

from app.core.config import get_settings
from app.db.base import Base
from app.db.seed import dumps_report, seed_demo_data, seed_users
from app.db.session import SessionLocal, engine


def ensure_audit_detail_column() -> None:
    inspector = inspect(engine)
    if "audit_log" not in inspector.get_table_names():
        return
    columns = {column["name"] for column in inspector.get_columns("audit_log")}
    if "detail" in columns:
        return
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE audit_log ADD COLUMN detail TEXT"))
    print("schema upgraded: audit_log.detail")


def ensure_citation_v11_columns() -> None:
    inspector = inspect(engine)
    if "citation" not in inspector.get_table_names():
        return
    columns = {column["name"] for column in inspector.get_columns("citation")}
    added: list[str] = []
    with engine.begin() as conn:
        if "page_no" not in columns:
            conn.execute(text("ALTER TABLE citation ADD COLUMN page_no INTEGER"))
            added.append("page_no")
        if "positions" not in columns:
            conn.execute(text("ALTER TABLE citation ADD COLUMN positions JSON"))
            added.append("positions")
    if added:
        print(f"schema upgraded: citation.{', citation.'.join(added)}")


def ensure_project_mentor_column() -> None:
    inspector = inspect(engine)
    if "project" not in inspector.get_table_names():
        return
    columns = {column["name"] for column in inspector.get_columns("project")}
    if "mentor_id" in columns:
        return
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE project ADD COLUMN mentor_id INTEGER"))
    print("schema upgraded: project.mentor_id")


def ensure_parse_status_searchable() -> None:
    inspector = inspect(engine)
    if "material" not in inspector.get_table_names():
        return
    with engine.begin() as conn:
        updated = conn.execute(
            text("UPDATE material SET parse_status = 'searchable' WHERE parse_status = 'ready'")
        ).rowcount
    if updated:
        print(f"schema upgraded: material.parse_status ready -> searchable ({updated})")


def ensure_chat_session_engine_columns() -> None:
    inspector = inspect(engine)
    if "chat_session" not in inspector.get_table_names():
        return
    columns = {column["name"] for column in inspector.get_columns("chat_session")}
    added: list[str] = []
    with engine.begin() as conn:
        if "engine_chat_id" not in columns:
            conn.execute(text("ALTER TABLE chat_session ADD COLUMN engine_chat_id VARCHAR(64)"))
            added.append("engine_chat_id")
        if "engine_session_id" not in columns:
            conn.execute(text("ALTER TABLE chat_session ADD COLUMN engine_session_id VARCHAR(64)"))
            added.append("engine_session_id")
    if added:
        print(f"schema upgraded: chat_session.{', chat_session.'.join(added)}")


if __name__ == "__main__":
    permissions_file = get_settings().permissions_file
    if not permissions_file.is_file():
        raise SystemExit(
            f"缺少权限矩阵 {permissions_file}；请从仓库 contracts/permissions.json 提供后再初始化"
        )
    Base.metadata.create_all(engine)
    ensure_audit_detail_column()
    ensure_citation_v11_columns()
    ensure_chat_session_engine_columns()
    ensure_project_mentor_column()
    ensure_parse_status_searchable()
    with SessionLocal() as db:
        created = seed_users(db)
        demo = seed_demo_data(db)
    print(f"tables created: {len(Base.metadata.tables)}")
    print(dumps_report(created))
    print(f"demo data: {demo}")
