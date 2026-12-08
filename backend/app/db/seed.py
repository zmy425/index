from __future__ import annotations

import json
import os
from datetime import date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import hash_password
from app.db.enums import (
    Classification,
    MaterialType,
    MilestoneStatus,
    ParseStatus,
    ProjectRole,
    ProjectStage,
    ProjectStatus,
    PublicScope,
    TaskStatus,
)
from app.db.models import (
    Material,
    MaterialVersion,
    Milestone,
    Project,
    ProjectMember,
    Role,
    Task,
    User,
    UserRole,
)

ROLE_SEED = [
    ("principal", "院长"),
    ("teacher", "教师"),
    ("student", "学生/项目成员"),
]

USER_SEED = [
    ("dean", "院长演示账号", "principal"),
    ("teacher", "教师演示账号", "teacher"),
    ("student", "学生演示账号", "student"),
]


def seed_roles(db: Session) -> dict[str, Role]:
    result: dict[str, Role] = {}
    for code, name in ROLE_SEED:
        role = db.execute(select(Role).where(Role.code == code)).scalar_one_or_none()
        if role is None:
            role = Role(code=code, name=name)
            db.add(role)
            db.flush()
        result[code] = role
    return result


def seed_users(db: Session, password: str | None = None) -> list[tuple[str, str]]:
    password = password or os.getenv("SEED_PASSWORD", "Passw0rd!")
    roles = seed_roles(db)
    created: list[tuple[str, str]] = []
    for account, name, role_code in USER_SEED:
        user = db.execute(select(User).where(User.account == account)).scalar_one_or_none()
        if user is None:
            user = User(name=name, account=account, pwd_hash=hash_password(password))
            db.add(user)
            db.flush()
            created.append((account, password))
        existing = db.execute(
            select(UserRole).where(
                UserRole.user_id == user.id,
                UserRole.role_id == roles[role_code].id,
            )
        ).scalar_one_or_none()
        if existing is None:
            db.add(UserRole(user_id=user.id, role_id=roles[role_code].id))
    db.commit()
    return created


def _user_by_account(db: Session, account: str) -> User:
    user = db.execute(select(User).where(User.account == account)).scalar_one()
    return user


def _ensure_project(
    db: Session,
    *,
    name: str,
    description: str,
    goals: str,
    owner_id: int,
    stage: ProjectStage,
    status: ProjectStatus,
    mentor_id: int | None = None,
    approved: bool = False,
) -> Project:
    project = db.execute(select(Project).where(Project.name == name)).scalars().first()
    if project is None:
        project = Project(
            name=name,
            description=description,
            goals=goals,
            owner_id=owner_id,
            mentor_id=mentor_id,
            stage=stage,
            status=status,
            public_scope=PublicScope.PROJECT,
            approved_at=datetime.utcnow() if approved else None,
        )
        db.add(project)
        db.flush()
    return project


def _ensure_member(
    db: Session,
    project: Project,
    user_id: int,
    role: ProjectRole,
) -> None:
    member = db.execute(
        select(ProjectMember).where(
            ProjectMember.project_id == project.id,
            ProjectMember.user_id == user_id,
        )
    ).scalars().first()
    if member is None:
        db.add(
            ProjectMember(
                project_id=project.id,
                user_id=user_id,
                role_in_project=role,
            )
        )
    elif member.quit_at is not None:
        member.quit_at = None
        member.role_in_project = role


def _ensure_material(
    db: Session,
    project: Project,
    *,
    title: str,
    material_type: MaterialType,
    classification: Classification,
    uploader_id: int,
    filename: str,
    size: int,
) -> None:
    material = db.execute(
        select(Material).where(
            Material.project_id == project.id,
            Material.title == title,
        )
    ).scalars().first()
    if material is not None:
        return
    storage_key = f"seed/{project.id}/{filename}"
    material = Material(
        project_id=project.id,
        type=material_type,
        classification=classification,
        title=title,
        uploader_id=uploader_id,
        current_version=1,
        storage_key=storage_key,
        filename=filename,
        size=size,
        mime_type="application/octet-stream",
        parse_status=ParseStatus.READY,
        retry_count=0,
    )
    db.add(material)
    db.flush()
    db.add(
        MaterialVersion(
            material_id=material.id,
            version_no=1,
            storage_key=storage_key,
            filename=filename,
            size=size,
            mime_type="application/octet-stream",
            uploader_id=uploader_id,
            is_current=True,
        )
    )


def _ensure_milestone(
    db: Session,
    project: Project,
    *,
    title: str,
    due_date: date,
    status: MilestoneStatus,
    owner_id: int,
    tasks: list[tuple[str, TaskStatus]],
) -> None:
    milestone = db.execute(
        select(Milestone).where(
            Milestone.project_id == project.id,
            Milestone.title == title,
        )
    ).scalars().first()
    if milestone is None:
        milestone = Milestone(
            project_id=project.id,
            title=title,
            due_date=due_date,
            status=status,
            owner_id=owner_id,
        )
        db.add(milestone)
        db.flush()
    for task_title, task_status in tasks:
        task = db.execute(
            select(Task).where(
                Task.milestone_id == milestone.id,
                Task.title == task_title,
            )
        ).scalars().first()
        if task is None:
            db.add(
                Task(
                    milestone_id=milestone.id,
                    title=task_title,
                    owner_id=owner_id,
                    due_date=due_date,
                    status=task_status,
                )
            )


def seed_demo_data(db: Session) -> dict[str, int]:
    """开发库最小演示数据；按名称/标题幂等，不覆盖已有业务改动。"""
    teacher = _user_by_account(db, "teacher")
    student = _user_by_account(db, "student")

    active = _ensure_project(
        db,
        name="智慧校园访客管理系统",
        description="校园访客仍靠纸质登记，进出记录无法追溯。",
        goals="实现线上预约、二维码核验、进出留痕。",
        owner_id=teacher.id,
        stage=ProjectStage.MATERIAL,
        status=ProjectStatus.ACTIVE,
        approved=True,
    )
    _ensure_member(db, active, teacher.id, ProjectRole.LEADER)
    _ensure_member(db, active, student.id, ProjectRole.STUDENT)

    pending = _ensure_project(
        db,
        name="实验室安全巡检数字化",
        description="实验室巡检记录分散，隐患整改缺少闭环。",
        goals="建立巡检模板、问题台账和整改提醒。",
        owner_id=student.id,
        mentor_id=teacher.id,
        stage=ProjectStage.INITIATION,
        status=ProjectStatus.PENDING,
    )
    _ensure_member(db, pending, student.id, ProjectRole.LEADER)
    _ensure_member(db, pending, teacher.id, ProjectRole.TEACHER)

    rejected = _ensure_project(
        db,
        name="毕业设计过程管理系统",
        description="毕业设计过程材料版本混乱，指导记录难汇总。",
        goals="统一过程材料与指导记录。",
        owner_id=teacher.id,
        stage=ProjectStage.INITIATION,
        status=ProjectStatus.REJECTED,
    )
    _ensure_member(db, rejected, teacher.id, ProjectRole.LEADER)
    _ensure_member(db, rejected, student.id, ProjectRole.STUDENT)

    closing = _ensure_project(
        db,
        name="校园能耗分析平台",
        description="楼宇能耗数据缺少统一分析和异常告警。",
        goals="完成能耗趋势分析和异常定位。",
        owner_id=teacher.id,
        stage=ProjectStage.CLOSING,
        status=ProjectStatus.CLOSING,
        approved=True,
    )
    _ensure_member(db, closing, teacher.id, ProjectRole.LEADER)
    _ensure_member(db, closing, student.id, ProjectRole.STUDENT)

    teacher_only = _ensure_project(
        db,
        name="教学质量监控数据看板",
        description="督导听课与评教数据分散，缺少统一看板。",
        goals="汇总听课、评教和整改数据，支持按学期查看。",
        owner_id=teacher.id,
        stage=ProjectStage.MATERIAL,
        status=ProjectStatus.ACTIVE,
        approved=True,
    )
    _ensure_member(db, teacher_only, teacher.id, ProjectRole.LEADER)

    _ensure_material(
        db,
        active,
        title="需求规格说明书",
        material_type=MaterialType.REQUIREMENT,
        classification=Classification.PROJECT,
        uploader_id=teacher.id,
        filename="需求规格说明书.docx",
        size=49152,
    )
    _ensure_material(
        db,
        active,
        title="验收报告",
        material_type=MaterialType.DELIVERABLE,
        classification=Classification.PUBLIC,
        uploader_id=student.id,
        filename="验收报告.pdf",
        size=98304,
    )
    _ensure_material(
        db,
        active,
        title="经费预算明细",
        material_type=MaterialType.PROCESS,
        classification=Classification.RESTRICTED,
        uploader_id=teacher.id,
        filename="经费预算明细.xlsx",
        size=24576,
    )

    _ensure_material(
        db,
        pending,
        title="项目申报书",
        material_type=MaterialType.REQUIREMENT,
        classification=Classification.PROJECT,
        uploader_id=student.id,
        filename="项目申报书.docx",
        size=32768,
    )
    _ensure_material(
        db,
        pending,
        title="调研记录",
        material_type=MaterialType.PROCESS,
        classification=Classification.RESTRICTED,
        uploader_id=student.id,
        filename="调研记录.pdf",
        size=40960,
    )

    _ensure_material(
        db,
        rejected,
        title="立项背景草稿",
        material_type=MaterialType.REQUIREMENT,
        classification=Classification.PROJECT,
        uploader_id=teacher.id,
        filename="立项背景草稿.docx",
        size=20480,
    )

    _ensure_material(
        db,
        closing,
        title="结项成果清单",
        material_type=MaterialType.DELIVERABLE,
        classification=Classification.PUBLIC,
        uploader_id=teacher.id,
        filename="结项成果清单.pdf",
        size=61440,
    )
    _ensure_material(
        db,
        closing,
        title="能耗分析报告",
        material_type=MaterialType.PROCESS,
        classification=Classification.RESTRICTED,
        uploader_id=teacher.id,
        filename="能耗分析报告.pdf",
        size=81920,
    )

    today = date.today()
    _ensure_milestone(
        db,
        active,
        title="需求确认",
        due_date=today + timedelta(days=7),
        status=MilestoneStatus.DONE,
        owner_id=teacher.id,
        tasks=[("完成访谈", TaskStatus.DONE), ("输出需求规格", TaskStatus.DONE)],
    )
    _ensure_milestone(
        db,
        active,
        title="上线验收",
        due_date=today + timedelta(days=30),
        status=MilestoneStatus.IN_PROGRESS,
        owner_id=student.id,
        tasks=[("联调测试", TaskStatus.DOING), ("准备验收材料", TaskStatus.TODO)],
    )
    _ensure_milestone(
        db,
        pending,
        title="开题准备",
        due_date=today + timedelta(days=10),
        status=MilestoneStatus.PLANNED,
        owner_id=student.id,
        tasks=[("补充指导教师意见", TaskStatus.TODO), ("完善申报书", TaskStatus.DOING)],
    )
    _ensure_milestone(
        db,
        rejected,
        title="重新论证",
        due_date=today + timedelta(days=14),
        status=MilestoneStatus.PLANNED,
        owner_id=teacher.id,
        tasks=[("调整目标", TaskStatus.TODO)],
    )
    _ensure_milestone(
        db,
        closing,
        title="结项归档",
        due_date=today + timedelta(days=3),
        status=MilestoneStatus.IN_PROGRESS,
        owner_id=teacher.id,
        tasks=[("整理成果包", TaskStatus.DOING), ("提交结项申请", TaskStatus.TODO)],
    )

    db.commit()
    return {
        "projects": 5,
        "materials": 8,
        "milestones": 5,
    }


def dumps_report(created: list[tuple[str, str]]) -> str:
    return json.dumps(
        {
            "seeded_accounts": [{"account": account, "password": password} for account, password in created],
            "hint": "仅开发环境使用；首次登录后请修改密码",
        },
        ensure_ascii=False,
        indent=2,
    )
