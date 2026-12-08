from __future__ import annotations

import os
import tempfile
from pathlib import Path

import pytest

TEST_DB = Path(tempfile.gettempdir()) / "kb_platform_test.db"
if TEST_DB.exists():
    TEST_DB.unlink()

TEST_STORAGE = Path(tempfile.gettempdir()) / "kb_platform_test_storage"
os.environ["DATABASE_URL"] = f"sqlite:///{TEST_DB.as_posix()}"
os.environ["STORAGE_DIR"] = str(TEST_STORAGE)
os.environ["JWT_SECRET"] = "test-secret-do-not-use-in-prod"
os.environ["RAGFLOW_MOCK"] = "1"
# 本机 .env 可能开着全局 agent；用例默认走经典链路，agent 由 _enable_agent(project) 显式开启
os.environ["RAGFLOW_AGENT_ID"] = ""
os.environ["REDIS_URL"] = "redis://127.0.0.1:1/0"


@pytest.fixture(scope="session")
def client():
    from fastapi.testclient import TestClient

    import app.db.models  # noqa: F401
    from app.db.base import Base
    from app.db.seed import seed_users
    from app.db.session import SessionLocal, engine
    from app.main import app

    Base.metadata.create_all(engine)
    with SessionLocal() as db:
        seed_users(db)

    with TestClient(app) as test_client:
        yield test_client


def login(client, account: str, password: str = "Passw0rd!") -> str:
    response = client.post("/api/v1/auth/login", json={"account": account, "password": password})
    assert response.status_code == 200, response.text
    return response.json()["data"]["token"]


def auth_header(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}
