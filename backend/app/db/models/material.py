from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.enums import Classification, MaterialType, ParseStatus, enum_column


class Material(Base):
    __tablename__ = "material"
    __table_args__ = (
        Index("ix_material_project_classification", "project_id", "classification"),
        Index("ix_material_project_parse_status", "project_id", "parse_status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("project.id", ondelete="CASCADE"), nullable=False
    )
    type: Mapped[MaterialType] = mapped_column(enum_column(MaterialType), nullable=False)
    classification: Mapped[Classification] = mapped_column(
        enum_column(Classification), nullable=False
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    uploader_id: Mapped[int] = mapped_column(ForeignKey("user.id"), nullable=False, index=True)

    current_version: Mapped[int] = mapped_column(nullable=False, default=1)
    storage_key: Mapped[str] = mapped_column(String(500), nullable=False)
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    size: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    mime_type: Mapped[str | None] = mapped_column(String(128), nullable=True)

    parse_status: Mapped[ParseStatus] = mapped_column(
        enum_column(ParseStatus), nullable=False, default=ParseStatus.UPLOADED
    )
    ragflow_doc_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    dataset_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    retry_count: Mapped[int] = mapped_column(nullable=False, default=0)
    parse_error: Mapped[str | None] = mapped_column(String(1000), nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(), onupdate=func.now()
    )


class UploadIdempotency(Base):
    __tablename__ = "upload_idempotency"
    __table_args__ = (
        UniqueConstraint("user_id", "idem_key", name="uq_upload_idempotency_user_key"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("user.id", ondelete="CASCADE"), nullable=False)
    idem_key: Mapped[str] = mapped_column(String(64), nullable=False)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("project.id", ondelete="CASCADE"), nullable=False
    )
    material_id: Mapped[int] = mapped_column(
        ForeignKey("material.id", ondelete="CASCADE"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())


class MaterialVersion(Base):
    __tablename__ = "material_version"
    __table_args__ = (
        UniqueConstraint("material_id", "version_no", name="uq_material_version_material_no"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    material_id: Mapped[int] = mapped_column(
        ForeignKey("material.id", ondelete="CASCADE"), nullable=False, index=True
    )
    version_no: Mapped[int] = mapped_column(nullable=False)
    storage_key: Mapped[str] = mapped_column(String(500), nullable=False)
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    size: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    mime_type: Mapped[str | None] = mapped_column(String(128), nullable=True)
    uploader_id: Mapped[int] = mapped_column(ForeignKey("user.id"), nullable=False)
    is_current: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
