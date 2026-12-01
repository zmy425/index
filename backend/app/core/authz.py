from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Iterable

from app.core.config import get_settings

logger = logging.getLogger(__name__)

LEVEL_ORDER = {"none": 0, "limited": 1, "full": 2}
ROLES = ("principal", "teacher", "student")


@dataclass(frozen=True)
class PermissionEntry:
    code: str
    name: str
    levels: dict[str, str]

    def level_for(self, role: str) -> str:
        return self.levels.get(role, "none")


class Policy:
    def __init__(self, document: dict) -> None:
        self.version: str = document.get("version", "0")
        self.functions: dict[str, PermissionEntry] = {}
        for item in document.get("functions", []):
            self.functions[item["code"]] = PermissionEntry(
                code=item["code"],
                name=item.get("name", item["code"]),
                levels={role: item.get(role, "none") for role in ROLES},
            )
        self.document = document

    def strictest_level(self, roles: Iterable[str], function_code: str) -> str:
        entry = self.functions.get(function_code)
        if entry is None:
            logger.warning("permission function not declared: %s", function_code)
            return "none"
        role_list = [r for r in roles if r in ROLES]
        if not role_list:
            return "none"
        return min((entry.level_for(r) for r in role_list), key=lambda level: LEVEL_ORDER[level])

    def can(self, roles: Iterable[str], function_code: str) -> bool:
        return self.strictest_level(roles, function_code) != "none"

    def classification(self) -> dict:
        return self.document.get("classification", {})

    def classification_visible(self, roles: Iterable[str], classification: str, is_uploader: bool = False) -> bool:
        visibility = self.classification().get("visibility", {}).get(classification)
        if visibility is None:
            return False
        role_list = [r for r in roles if r in ROLES]
        if not role_list:
            return False
        decisions = []
        for role in role_list:
            value = visibility.get(role, "none")
            if value == "own":
                decisions.append("full" if is_uploader else "none")
            else:
                decisions.append(value)
        return min(decisions, key=lambda level: LEVEL_ORDER[level]) != "none"


def load_policy(path: Path) -> Policy:
    with path.open("r", encoding="utf-8") as fh:
        return Policy(json.load(fh))


@lru_cache
def get_policy() -> Policy:
    return load_policy(get_settings().permissions_file)
