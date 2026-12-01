from __future__ import annotations

from fastapi import APIRouter

from app.api.v1 import admin, auth, chat, health, materials, permissions, projects

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(permissions.router)
api_router.include_router(admin.router)
api_router.include_router(projects.router)
api_router.include_router(materials.router)
api_router.include_router(chat.router)
