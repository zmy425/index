from __future__ import annotations

from fastapi import APIRouter, BackgroundTasks, Request
from pydantic import BaseModel

from app.api.deps import DbSession, require_function
from app.core.responses import envelope
from app.db.enums import AnalysisType
from app.services.analysis import (
    create_run,
    get_run,
    list_runs,
    run_analysis_job,
)

router = APIRouter(tags=["analysis"])


class AnalysisCreateRequest(BaseModel):
    type: AnalysisType


@router.get("/projects/{project_id}/analyses")
def list_project_analyses(
    project_id: int,
    db: DbSession,
    type: AnalysisType | None = None,
    principal=require_function("analysis:run"),
) -> dict:
    return envelope(list_runs(db, principal, project_id, type))


@router.post("/projects/{project_id}/analyses", status_code=202)
def create_project_analysis(
    project_id: int,
    body: AnalysisCreateRequest,
    background_tasks: BackgroundTasks,
    request: Request,
    db: DbSession,
    principal=require_function("analysis:run"),
) -> dict:
    run = create_run(db, principal, project_id, body.type)
    background_tasks.add_task(run_analysis_job, run["id"])
    request.state.audit_action = "analysis.create"
    request.state.audit_target_type = "analysis"
    request.state.audit_target_id = str(run["id"])
    request.state.audit_scope = f"project:{project_id}"
    return envelope(run)


@router.get("/analyses/{analysis_id}")
def get_analysis(
    analysis_id: int,
    db: DbSession,
    principal=require_function("analysis:run"),
) -> dict:
    return envelope(get_run(db, principal, analysis_id))
