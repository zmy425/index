from __future__ import annotations

import json
import logging
from collections import Counter
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import Principal, load_user_roles
from app.core.config import get_settings
from app.core.errors import ApiError, ErrorCode
from app.core.time_utils import isoformat_cst
from app.db.enums import (
    AnalysisStatus,
    AnalysisType,
    MaterialType,
    MilestoneStatus,
    ParseStatus,
    TaskStatus,
)
from app.db.models import AnalysisRun, Material, Milestone, Project, ProjectMember, Task, User
from app.db.session import SessionLocal
from app.engine.factory import get_engine_client
from app.services.projects import ensure_project_visible
from app.services.retrieval_scope import get_retrieval_scope

logger = logging.getLogger(__name__)

_MATERIAL_TYPE_LABELS = {
    MaterialType.REQUIREMENT: "需求",
    MaterialType.MINUTES: "会议纪要",
    MaterialType.PROCESS: "过程",
    MaterialType.DELIVERABLE: "交付物",
}

_ANALYSIS_TYPE_LABELS = {
    AnalysisType.PROGRESS: "进度与风险",
    AnalysisType.QUALITY: "材料质量",
    AnalysisType.COLLABORATION: "协作情况",
}


def _can_view_all(roles: list[str]) -> bool:
    return "principal" in roles or "teacher" in roles


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _run_payload(db: Session, run: AnalysisRun) -> dict:
    requester = db.get(User, run.requester_id)
    return {
        "id": run.id,
        "project_id": run.project_id,
        "type": run.type.value,
        "status": run.status.value,
        "requester": {"id": requester.id, "name": requester.name} if requester else None,
        "result": run.result_json,
        "created_at": isoformat_cst(run.created_at),
        "finished_at": isoformat_cst(run.finished_at),
    }


def list_runs(
    db: Session,
    principal: Principal,
    project_id: int,
    analysis_type: AnalysisType | None = None,
) -> list[dict]:
    ensure_project_visible(db, principal, project_id)
    stmt = select(AnalysisRun).where(AnalysisRun.project_id == project_id)
    if analysis_type is not None:
        stmt = stmt.where(AnalysisRun.type == analysis_type)
    # 学生只看自己发起的记录，避免教师结果里的全院视角外泄
    if not _can_view_all(principal.roles):
        stmt = stmt.where(AnalysisRun.requester_id == principal.user.id)
    stmt = stmt.order_by(AnalysisRun.created_at.desc(), AnalysisRun.id.desc())
    runs = list(db.execute(stmt).scalars())
    return [_run_payload(db, run) for run in runs]


def get_run(db: Session, principal: Principal, analysis_id: int) -> dict:
    run = db.get(AnalysisRun, analysis_id)
    if run is None:
        raise ApiError(ErrorCode.NOT_FOUND_OR_DENIED)
    ensure_project_visible(db, principal, run.project_id)
    if not _can_view_all(principal.roles) and run.requester_id != principal.user.id:
        raise ApiError(ErrorCode.NOT_FOUND_OR_DENIED)
    return _run_payload(db, run)


def create_run(
    db: Session,
    principal: Principal,
    project_id: int,
    analysis_type: AnalysisType,
) -> dict:
    ensure_project_visible(db, principal, project_id)
    run = AnalysisRun(
        project_id=project_id,
        requester_id=principal.user.id,
        type=analysis_type,
        status=AnalysisStatus.QUEUED,
    )
    db.add(run)
    db.commit()
    db.refresh(run)
    return _run_payload(db, run)


def run_analysis_job(analysis_id: int) -> None:
    db = SessionLocal()
    try:
        run = db.get(AnalysisRun, analysis_id)
        if run is None:
            return
        run.status = AnalysisStatus.RUNNING
        db.commit()

        run.result_json = _build_result(
            db, run.type, run.project_id, requester_id=run.requester_id
        )
        run.status = AnalysisStatus.DONE
        run.finished_at = _utcnow()
        db.commit()
    except Exception:
        logger.exception("analysis run failed analysis=%s", analysis_id)
        db.rollback()
        run = db.get(AnalysisRun, analysis_id)
        if run is not None:
            run.status = AnalysisStatus.FAILED
            run.finished_at = _utcnow()
            db.commit()
    finally:
        db.close()


def _project_tasks(db: Session, project_id: int) -> list[Task]:
    milestone_ids = list(
        db.execute(select(Milestone.id).where(Milestone.project_id == project_id)).scalars()
    )
    if not milestone_ids:
        return []
    return list(
        db.execute(select(Task).where(Task.milestone_id.in_(milestone_ids))).scalars()
    )


def _build_result(
    db: Session,
    analysis_type: AnalysisType,
    project_id: int,
    *,
    requester_id: int,
) -> dict:
    result = _rule_result(db, analysis_type, project_id)
    result["engine"] = "rule"
    result["degraded"] = False

    agent_id = get_settings().ragflow_analysis_agent_id
    if not agent_id:
        return result

    try:
        dataset_ids, document_ids = get_retrieval_scope(
            db,
            project_id=project_id,
            user_id=requester_id,
            roles=load_user_roles(db, requester_id),
        )
        material_ids = _ready_material_ids(db, project_id, document_ids)
        if not dataset_ids or not material_ids:
            # 没有该发起人可见且已解析的材料，智能体没有可引用的依据
            return result
        answer = _agent_summary(
            db,
            agent_id=agent_id,
            project_id=project_id,
            analysis_type=analysis_type,
            requester_id=requester_id,
            dataset_ids=dataset_ids,
            material_ids=material_ids,
            rule_result=result,
        )
        if answer:
            result["summary"] = answer
            result["engine"] = "ragflow_agent"
        else:
            result["degraded"] = True
    except Exception:
        logger.exception("analysis agent failed project=%s", project_id)
        result["degraded"] = True
    return result


def _rule_result(db: Session, analysis_type: AnalysisType, project_id: int) -> dict:
    if analysis_type is AnalysisType.PROGRESS:
        return _progress_result(db, project_id)
    if analysis_type is AnalysisType.QUALITY:
        return _quality_result(db, project_id)
    return _collaboration_result(db, project_id)


def _ready_material_ids(
    db: Session, project_id: int, document_ids: list[str]
) -> list[str]:
    if not document_ids:
        return []
    rows = db.execute(
        select(Material.id).where(
            Material.project_id == project_id,
            Material.ragflow_doc_id.in_(document_ids),
            Material.parse_status == ParseStatus.READY,
        )
    ).scalars()
    return sorted((str(material_id) for material_id in rows), key=int)


def _analysis_question(
    db: Session,
    project_id: int,
    analysis_type: AnalysisType,
    rule_result: dict,
) -> str:
    project_name = db.execute(
        select(Project.name).where(Project.id == project_id)
    ).scalar_one_or_none() or f"#{project_id}"
    metrics = "；".join(
        f"{item['label']}={item['value']}" for item in rule_result["metrics"]
    )
    risks = "；".join(rule_result["risks"]) or "无"
    return (
        "你是项目知识库的分析助手。请结合项目材料与下列统计结果，输出一段中文分析解读"
        "（200 字以内），指出主要风险并给出可执行建议。"
        "只使用材料和统计中的事实，不要编造；材料不足时直接说明“材料不足”。\n"
        f"项目：{project_name}\n"
        f"分析类型：{_ANALYSIS_TYPE_LABELS[analysis_type]}\n"
        f"统计摘要：{rule_result['summary']}\n"
        f"指标：{metrics}\n"
        f"规则识别的风险：{risks}"
    )


def _agent_inputs(dataset_ids: list[str], material_ids: list[str]) -> dict:
    # 与问答 agent 相同的 DSL 约定：Begin 固定声明 ds1/ds2/ds3 + filter_value(line)，
    # Retrieval 用 material_id in filter_value 做材料级过滤。
    ids = list(dataset_ids) or [""]
    padded = (ids * 3)[:3]
    inputs = {
        f"ds{index + 1}": {"value": value, "type": "line"}
        for index, value in enumerate(padded)
    }
    inputs["filter_value"] = {
        "value": json.dumps(material_ids, ensure_ascii=False),
        "type": "line",
    }
    return inputs


def _agent_summary(
    db: Session,
    *,
    agent_id: str,
    project_id: int,
    analysis_type: AnalysisType,
    requester_id: int,
    dataset_ids: list[str],
    material_ids: list[str],
    rule_result: dict,
) -> str:
    settings = get_settings()
    engine = get_engine_client(db=db, project_id=project_id)
    completion = engine.agent_chat_completion(
        agent_id,
        _analysis_question(db, project_id, analysis_type, rule_result),
        stream=False,
        inputs=_agent_inputs(dataset_ids, material_ids),
        user_id=str(requester_id),
        read_timeout=settings.ragflow_analysis_timeout_read_seconds,
    )
    return completion.answer.strip()


def _progress_result(db: Session, project_id: int) -> dict:
    milestones = list(
        db.execute(select(Milestone).where(Milestone.project_id == project_id)).scalars()
    )
    tasks = _project_tasks(db, project_id)
    today = date.today()

    done_milestones = [m for m in milestones if m.status is MilestoneStatus.DONE]
    overdue_milestones = [
        m
        for m in milestones
        if m.status is not MilestoneStatus.DONE and m.due_date < today
    ]
    done_tasks = [t for t in tasks if t.status is TaskStatus.DONE]
    overdue_tasks = [
        t
        for t in tasks
        if t.status is TaskStatus.OVERDUE
        or (t.status is not TaskStatus.DONE and t.due_date is not None and t.due_date < today)
    ]
    rate = round(len(done_tasks) * 100 / len(tasks)) if tasks else 0

    covered = {t.milestone_id for t in tasks}
    orphan_milestones = [m for m in milestones if m.id not in covered]

    risks = [f"任务「{t.title}」已逾期" for t in overdue_tasks[:5]]
    risks += [f"里程碑「{m.title}」已逾期" for m in overdue_milestones[:5]]
    risks += [f"里程碑「{m.title}」还没有任务" for m in orphan_milestones[:5]]

    if not milestones:
        summary = "项目还没有里程碑，先拆解阶段目标再发起进度分析更有意义。"
    else:
        summary = (
            f"共 {len(milestones)} 个里程碑、{len(tasks)} 个任务；"
            f"里程碑完成 {len(done_milestones)} 个，任务完成 {len(done_tasks)} 个，"
            f"任务完成率 {rate}%，当前逾期任务 {len(overdue_tasks)} 个。"
        )
    return {
        "summary": summary,
        "metrics": [
            {"label": "里程碑完成", "value": f"{len(done_milestones)}/{len(milestones)}"},
            {"label": "任务完成率", "value": f"{rate}%"},
            {"label": "逾期任务", "value": str(len(overdue_tasks))},
            {"label": "逾期里程碑", "value": str(len(overdue_milestones))},
        ],
        "risks": risks,
    }


def _quality_result(db: Session, project_id: int) -> dict:
    materials = list(
        db.execute(select(Material).where(Material.project_id == project_id)).scalars()
    )
    counter = Counter(material.type for material in materials)
    missing = [material_type for material_type in MaterialType if counter[material_type] == 0]
    ready = [m for m in materials if m.parse_status is ParseStatus.READY]
    failed = [m for m in materials if m.parse_status is ParseStatus.FAILED]

    risks = [
        f"缺少「{_MATERIAL_TYPE_LABELS[material_type]}」类材料"
        for material_type in missing
    ]
    if failed:
        risks.append(f"{len(failed)} 份材料解析失败，问答将检索不到这些材料")

    missing_names = "、".join(_MATERIAL_TYPE_LABELS[t] for t in missing) or "无"
    summary = (
        f"共 {len(materials)} 份材料，其中 {len(ready)} 份可检索；"
        f"缺失材料类型：{missing_names}。"
    )
    return {
        "summary": summary,
        "metrics": [
            {"label": "材料总数", "value": str(len(materials))},
            {"label": "可检索材料", "value": str(len(ready))},
            {"label": "缺失类型", "value": str(len(missing))},
            {"label": "解析失败", "value": str(len(failed))},
        ],
        "risks": risks,
    }


def _collaboration_result(db: Session, project_id: int) -> dict:
    members = list(
        db.execute(
            select(ProjectMember, User)
            .join(User, User.id == ProjectMember.user_id)
            .where(
                ProjectMember.project_id == project_id,
                ProjectMember.quit_at.is_(None),
            )
        ).all()
    )
    tasks = _project_tasks(db, project_id)
    milestones = list(
        db.execute(select(Milestone).where(Milestone.project_id == project_id)).scalars()
    )
    since = _utcnow() - timedelta(days=30)
    recent_minutes = list(
        db.execute(
            select(Material).where(
                Material.project_id == project_id,
                Material.type == MaterialType.MINUTES,
                Material.created_at >= since,
            )
        ).scalars()
    )

    owned = Counter(t.owner_id for t in tasks if t.owner_id is not None)
    unassigned = [t for t in tasks if t.owner_id is None]
    idle_members = [user.name for member, user in members if owned[member.user_id] == 0]
    ownerless_milestones = [m for m in milestones if m.owner_id is None]

    risks = [f"任务「{t.title}」没有责任人" for t in unassigned[:5]]
    if idle_members:
        risks.append(f"{len(idle_members)} 名成员暂无负责任务")
    risks += [f"里程碑「{m.title}」没有负责人" for m in ownerless_milestones[:5]]

    summary = (
        f"当前 {len(members)} 名成员，近 30 天会议纪要 {len(recent_minutes)} 份；"
        f"未指派任务 {len(unassigned)} 个，暂无任务的成员 {len(idle_members)} 名。"
    )
    return {
        "summary": summary,
        "metrics": [
            {"label": "项目成员", "value": str(len(members))},
            {"label": "近30天会议", "value": str(len(recent_minutes))},
            {"label": "未指派任务", "value": str(len(unassigned))},
            {"label": "无任务成员", "value": str(len(idle_members))},
        ],
        "risks": risks,
    }
