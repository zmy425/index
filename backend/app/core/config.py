from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[2]
REPO_ROOT = BACKEND_DIR.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(REPO_ROOT / ".env", BACKEND_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_env: str = "dev"
    app_port: int = 8000
    app_base_path: str = "/api/v1"
    cors_origins: str = "http://localhost:5173,http://localhost:5174"
    jwt_secret: str = "dev-only-change-me"
    jwt_expire_seconds: int = 7200
    log_level: str = "INFO"

    storage_dir: Path = BACKEND_DIR / "storage"
    download_signing_secret: str = ""
    download_url_expire_seconds: int = 600
    max_upload_bytes: int = 50 * 1024 * 1024

    database_url: str = f"sqlite:///{(BACKEND_DIR / 'kb_dev.db').as_posix()}"
    redis_url: str = "redis://localhost:6379/0"
    redis_socket_connect_timeout_seconds: float = 0.5
    redis_socket_timeout_seconds: float = 1.0
    redis_retry_seconds: float = 30.0

    ragflow_version: str = "CHANGE_ME"
    ragflow_base_url: str = "http://localhost:9380"
    ragflow_timeout_connect_seconds: int = 5
    ragflow_timeout_read_seconds: int = 30
    ragflow_stream_first_token_timeout_seconds: int = 10
    ragflow_mock: bool = True
    ragflow_key_scope: str = "platform"
    ragflow_api_key: str = ""
    ragflow_alt_api_key: str = ""
    ragflow_default_parser: str = "general"
    ragflow_embedding_mode: str = "auto"
    ragflow_embedding_model: str = ""
    ragflow_agent_id: str = ""
    ragflow_agent_timeout_read_seconds: int = 120
    ragflow_analysis_agent_id: str = ""
    ragflow_analysis_timeout_read_seconds: int = 120
    vault_master_key: str = ""

    authz_version_key_prefix: str = "authz:ver:"
    authz_cache_ttl_seconds: int = 300

    chat_max_concurrency: int = 50
    chat_queue_max: int = 200

    permissions_file: Path = REPO_ROOT / "contracts" / "permissions.json"

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")

    @property
    def cors_origin_list(self) -> list[str]:
        return [item.strip() for item in self.cors_origins.split(",") if item.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
