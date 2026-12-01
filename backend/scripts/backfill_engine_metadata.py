from __future__ import annotations

import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select

from app.db.models import Material
from app.db.session import SessionLocal
from app.engine.factory import get_engine_client
from app.services.metadata import material_metadata


def main() -> int:
    from app.core.config import get_settings

    dry_run = "--dry-run" in sys.argv[1:]
    total = 0
    ok = 0
    failed: list[tuple[int, str]] = []

    with SessionLocal() as db:
        materials = list(
            db.execute(
                select(Material).where(
                    Material.ragflow_doc_id.is_not(None),
                    Material.dataset_id.is_not(None),
                )
            ).scalars()
        )
        by_project: dict[int, list[Material]] = defaultdict(list)
        for material in materials:
            by_project[material.project_id].append(material)

        for project_id, project_materials in by_project.items():
            if dry_run:
                for material in project_materials:
                    total += 1
                    print(
                        f"[dry-run] material={material.id} "
                        f"doc={material.ragflow_doc_id} meta={material_metadata(material)}"
                    )
                continue

            engine = get_engine_client(db=db, project_id=project_id)
            try:
                for material in project_materials:
                    total += 1
                    try:
                        engine.update_document_metadata(
                            material.dataset_id,
                            material.ragflow_doc_id,
                            material_metadata(material),
                        )
                    except Exception as exc:  # noqa: BLE001 - 逐条记录，最后统一退出码
                        failed.append((material.id, str(exc)))
                    else:
                        ok += 1
            finally:
                if hasattr(engine, "close"):
                    engine.close()

    settings = get_settings()
    print(
        f"engine={'mock' if settings.ragflow_mock else 'real'} "
        f"dry_run={dry_run} total={total} ok={ok} failed={len(failed)}"
    )
    for material_id, reason in failed:
        print(f"  material={material_id} error={reason}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
