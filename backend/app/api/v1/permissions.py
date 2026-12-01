from __future__ import annotations

from fastapi import APIRouter

from app.api.deps import CurrentPrincipal
from app.core.authz import get_policy
from app.core.responses import envelope

router = APIRouter(tags=["admin"])


@router.get("/admin/permissions")
def get_permissions(principal: CurrentPrincipal) -> dict:
    del principal
    return envelope(get_policy().document)
