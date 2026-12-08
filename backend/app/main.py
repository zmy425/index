from __future__ import annotations

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1 import api_router, health
from app.core.config import get_settings
from app.core.handlers import register_exception_handlers
from app.core.logging import setup_logging
from app.middleware.audit import AuditMiddleware
from app.middleware.request_context import RequestContextMiddleware

settings = get_settings()
setup_logging()

app = FastAPI(
    title="项目团队智能化知识库平台 API",
    version="1.4.0",
    docs_url=f"{settings.app_base_path}/docs",
    redoc_url=f"{settings.app_base_path}/redoc",
    openapi_url=f"{settings.app_base_path}/openapi.json",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Request-Id"],
)
app.add_middleware(AuditMiddleware)
app.add_middleware(RequestContextMiddleware)

register_exception_handlers(app)
app.include_router(health.router, include_in_schema=False)
app.include_router(api_router, prefix=settings.app_base_path)
