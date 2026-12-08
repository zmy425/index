from __future__ import annotations

from enum import Enum

from sqlalchemy import Enum as SAEnum


def enum_column(enum_cls: type[Enum], length: int = 32) -> SAEnum:
    return SAEnum(
        enum_cls,
        native_enum=False,
        length=length,
        values_callable=lambda members: [member.value for member in members],
        validate_strings=True,
    )


class UserStatus(str, Enum):
    ACTIVE = "active"
    DISABLED = "disabled"


class ProjectStage(str, Enum):
    INITIATION = "initiation"
    MATERIAL = "material"
    ANALYSIS = "analysis"
    CLOSING = "closing"
    ARCHIVED = "archived"


class ProjectStatus(str, Enum):
    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    REJECTED = "rejected"
    CLOSING = "closing"
    ARCHIVED = "archived"


class ProjectRole(str, Enum):
    TEACHER = "teacher"
    STUDENT = "student"
    LEADER = "leader"


class PublicScope(str, Enum):
    PROJECT = "project"
    PUBLIC = "public"


class MilestoneStatus(str, Enum):
    PLANNED = "planned"
    IN_PROGRESS = "in_progress"
    DONE = "done"
    OVERDUE = "overdue"


class TaskStatus(str, Enum):
    TODO = "todo"
    DOING = "doing"
    DONE = "done"
    OVERDUE = "overdue"


class MaterialType(str, Enum):
    REQUIREMENT = "requirement"
    MINUTES = "minutes"
    PROCESS = "process"
    DELIVERABLE = "deliverable"


class Classification(str, Enum):
    PUBLIC = "public"
    PROJECT = "project"
    RESTRICTED = "restricted"


class ParseStatus(str, Enum):
    UPLOADED = "uploaded"
    PARSING = "parsing"
    READY = "searchable"
    FAILED = "failed"


class AnalysisType(str, Enum):
    PROGRESS = "progress"
    QUALITY = "quality"
    COLLABORATION = "collaboration"


class AnalysisStatus(str, Enum):
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


class JoinRequestStatus(str, Enum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


class CloseRequestStatus(str, Enum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


class MessageRole(str, Enum):
    USER = "user"
    ASSISTANT = "assistant"


class AuditResult(str, Enum):
    SUCCESS = "success"
    DENIED = "denied"
    FAILED = "failed"
