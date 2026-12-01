from __future__ import annotations

from app.db.models import Material


def material_metadata(material: Material) -> dict[str, str]:
    """引擎文档元数据：问答过滤只依赖 owner_id 与 classification，其余用于回溯。"""
    return {
        "owner_id": str(material.uploader_id),
        "classification": material.classification.value,
        "project_id": str(material.project_id),
        "material_id": str(material.id),
        "material_type": material.type.value,
        "version_no": str(material.current_version),
    }
