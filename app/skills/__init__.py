"""Skill 注册入口：场景一 skill 集 + 统一 registry 构造。"""
from __future__ import annotations

from app.skills.base import (
    SkillContext,
    SkillExecutionError,
    SkillOutcome,
    SkillRegistry,
    SkillSpec,
)
from app.skills.manifest import (
    ManifestError,
    SkillManifest,
    default_manifest_dir,
    load_manifest_file,
    load_manifests_dir,
    parse_manifest,
    validate_payload,
)
from app.skills.scenario1 import register_scenario1_skills

__all__ = [
    "ManifestError",
    "SkillContext",
    "SkillExecutionError",
    "SkillManifest",
    "SkillOutcome",
    "SkillRegistry",
    "SkillSpec",
    "build_registry",
    "default_manifest_dir",
    "load_manifest_file",
    "load_manifests_dir",
    "parse_manifest",
    "register_scenario1_skills",
    "validate_payload",
]


def build_registry() -> SkillRegistry:
    """当前 M0 注册表：场景一（智能筛选）技能集。"""
    registry = SkillRegistry()
    register_scenario1_skills(registry)
    return registry
