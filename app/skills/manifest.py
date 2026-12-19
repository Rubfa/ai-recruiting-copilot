"""Skill manifest 加载器与确定性 schema 校验（G4）。

契约：
- 每个 Skill 一份 `manifest.yaml`（`app/skills/manifests/<skill-name>/manifest.yaml`），
  注册表从 manifest 读取 name/version/description/prompt_version/deterministic/入参出参 schema；
- YAML 加载只走 `yaml.safe_load`，并在加载前用 `yaml.scan` 拒绝任何非核心 tag（如
  `!!python/object/apply`、`!custom`），拒绝任何危险 tag 时不执行、不构造任何对象；
- 入参/出参校验是确定性代码：支持 JSON Schema 子集
  （type/properties/required/additionalProperties/items/enum/anyOf/minLength/maxLength/minimum/maximum）。
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Iterable

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


# --------------------------------------------------------------------------- #
# 错误模型
# --------------------------------------------------------------------------- #
class ManifestError(Exception):
    """manifest 加载/校验失败（结构化错误码，便于注册入口 fail-closed）。

    不继承 ValueError：避免被 Pydantic 包装成 ValidationError 而丢失错误码。
    """

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"[{code}] {message}")
        self.code = code
        self.message = message


# --------------------------------------------------------------------------- #
# 安全 YAML 加载：safe_load + 危险 tag 显式拒绝
# --------------------------------------------------------------------------- #
_ALLOWED_TAG_PREFIX = "tag:yaml.org,2002:"
_ALLOWED_CORE_TAGS = frozenset(
    {"str", "int", "float", "bool", "null", "seq", "map", "timestamp", "merge", "value"}
)


def assert_only_safe_yaml_tags(text: str, source: str = "<yaml>") -> None:
    """扫描 YAML token 流，拒绝任何非核心 tag（先拒绝，再 safe_load）。"""
    try:
        tokens = list(yaml.scan(text, Loader=yaml.SafeLoader))
    except yaml.YAMLError as exc:
        raise ManifestError("YAML_PARSE_ERROR", f"{source}: YAML 解析失败: {str(exc)[:200]}") from exc
    for token in tokens:
        if isinstance(token, yaml.TagToken):
            raw = token.value
            handle, suffix = raw if isinstance(raw, tuple) else ("", str(raw or ""))
            handle = handle or ""
            suffix = suffix or ""
            if handle == "!!":
                safe = suffix in _ALLOWED_CORE_TAGS
            elif handle == "" and suffix.startswith(_ALLOWED_TAG_PREFIX):
                safe = suffix[len(_ALLOWED_TAG_PREFIX):] in _ALLOWED_CORE_TAGS
            else:
                safe = False
            if not safe:
                shown = f"{handle}{suffix}" if handle else suffix
                raise ManifestError(
                    "DANGEROUS_YAML_TAG",
                    f"{source}: 拒绝危险/非白名单 YAML tag {shown!r}",
                )


def safe_load_yaml(text: str, source: str = "<yaml>") -> Any:
    """唯一 YAML 入口：先 tag 白名单扫描，再 yaml.safe_load。"""
    assert_only_safe_yaml_tags(text, source)
    try:
        return yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ManifestError("YAML_PARSE_ERROR", f"{source}: YAML 解析失败: {str(exc)[:200]}") from exc


# --------------------------------------------------------------------------- #
# JSON Schema 子集：结构校验 + 数据校验
# --------------------------------------------------------------------------- #
_SCHEMA_TYPES = frozenset({"object", "array", "string", "number", "integer", "boolean", "null"})
_SCHEMA_KEYS = frozenset(
    {
        "type",
        "properties",
        "required",
        "additionalProperties",
        "items",
        "enum",
        "anyOf",
        "minLength",
        "maxLength",
        "minimum",
        "maximum",
        "description",
        "title",
    }
)


def check_schema_structure(schema: Any, where: str = "$") -> None:
    """校验 manifest 中 schema 本身合法（fail-closed）。"""
    if not isinstance(schema, dict):
        raise ManifestError("MANIFEST_INVALID_SCHEMA", f"{where}: schema 必须是对象")
    unknown = sorted(set(schema) - _SCHEMA_KEYS)
    if unknown:
        raise ManifestError("MANIFEST_INVALID_SCHEMA", f"{where}: 不支持的 schema 关键字 {unknown}")
    if "type" in schema:
        t = schema["type"]
        types = [t] if isinstance(t, str) else t
        if (
            not isinstance(types, list)
            or not types
            or any(not isinstance(x, str) or x not in _SCHEMA_TYPES for x in types)
        ):
            raise ManifestError("MANIFEST_INVALID_SCHEMA", f"{where}: 非法 type={t!r}")
    if "properties" in schema:
        props = schema["properties"]
        if not isinstance(props, dict):
            raise ManifestError("MANIFEST_INVALID_SCHEMA", f"{where}.properties 必须是对象")
        for key, sub in props.items():
            check_schema_structure(sub, f"{where}.properties.{key}")
    if "required" in schema:
        req = schema["required"]
        if not isinstance(req, list) or any(not isinstance(x, str) for x in req):
            raise ManifestError("MANIFEST_INVALID_SCHEMA", f"{where}.required 必须是字符串数组")
    if "additionalProperties" in schema and not isinstance(schema["additionalProperties"], bool):
        raise ManifestError("MANIFEST_INVALID_SCHEMA", f"{where}.additionalProperties 只能是 bool")
    if "items" in schema:
        check_schema_structure(schema["items"], f"{where}.items")
    if "enum" in schema:
        enum = schema["enum"]
        if not isinstance(enum, list) or not enum:
            raise ManifestError("MANIFEST_INVALID_SCHEMA", f"{where}.enum 必须是非空数组")
    if "anyOf" in schema:
        any_of = schema["anyOf"]
        if not isinstance(any_of, list) or not any_of:
            raise ManifestError("MANIFEST_INVALID_SCHEMA", f"{where}.anyOf 必须是非空数组")
        for i, sub in enumerate(any_of):
            check_schema_structure(sub, f"{where}.anyOf[{i}]")
    for key in ("minLength", "maxLength", "minimum", "maximum"):
        if key in schema and (not isinstance(schema[key], (int, float)) or isinstance(schema[key], bool)):
            raise ManifestError("MANIFEST_INVALID_SCHEMA", f"{where}.{key} 必须是数字")


def _type_ok(expected: str, value: Any) -> bool:
    if expected == "object":
        return isinstance(value, dict)
    if expected == "array":
        return isinstance(value, list)
    if expected == "string":
        return isinstance(value, str)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "null":
        return value is None
    return False


def validate_payload(schema: dict[str, Any], data: Any, path: str = "$") -> list[str]:
    """按 schema 校验数据，返回错误列表（空列表=通过）。确定性、不抛异常。"""
    errors: list[str] = []
    if not isinstance(schema, dict) or not schema:
        return errors
    if "anyOf" in schema:
        branches = [validate_payload(sub, data, path) for sub in schema["anyOf"]]
        if not any(not b for b in branches):
            errors.append(f"{path}: 不满足 anyOf 任一分支")
    expected = schema.get("type")
    if expected is not None:
        types = [expected] if isinstance(expected, str) else list(expected)
        if not any(_type_ok(str(t), data) for t in types):
            errors.append(f"{path}: 期望类型 {'|'.join(str(t) for t in types)}，实际 {type(data).__name__}")
            return errors
    if "enum" in schema and data not in schema["enum"]:
        errors.append(f"{path}: 取值 {data!r} 不在枚举 {schema['enum']!r} 中")
    if isinstance(data, str):
        if "minLength" in schema and len(data) < int(schema["minLength"]):
            errors.append(f"{path}: 字符串长度 {len(data)} < {schema['minLength']}")
        if "maxLength" in schema and len(data) > int(schema["maxLength"]):
            errors.append(f"{path}: 字符串长度 {len(data)} > {schema['maxLength']}")
    if isinstance(data, (int, float)) and not isinstance(data, bool):
        if "minimum" in schema and data < schema["minimum"]:
            errors.append(f"{path}: 数值 {data} < 最小值 {schema['minimum']}")
        if "maximum" in schema and data > schema["maximum"]:
            errors.append(f"{path}: 数值 {data} > 最大值 {schema['maximum']}")
    if isinstance(data, dict):
        for key in schema.get("required", []):
            if key not in data:
                errors.append(f"{path}: 缺少必填字段 {key!r}")
        props = schema.get("properties", {})
        for key, sub in props.items():
            if key in data:
                errors.extend(validate_payload(sub, data[key], f"{path}.{key}"))
        if schema.get("additionalProperties") is False:
            extra = sorted(set(data) - set(props))
            for key in extra:
                errors.append(f"{path}: 不允许的额外字段 {key!r}")
    if isinstance(data, list) and "items" in schema:
        for i, item in enumerate(data):
            errors.extend(validate_payload(schema["items"], item, f"{path}[{i}]"))
    return errors


# --------------------------------------------------------------------------- #
# Manifest 模型
# --------------------------------------------------------------------------- #
_NAME_RE = re.compile(r"^[a-z][a-z0-9-]*$")
_HANDLER_RE = re.compile(r"^_[a-z][a-z0-9_]*$")
_VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")
ALLOWED_SIDE_EFFECTS = frozenset({"read_file"})
REQUIRED_LIMIT_KEYS = ("max_input_chars", "max_output_chars")


class SkillManifest(BaseModel):
    """单个 Skill 的 manifest.yaml 契约（extra=forbid，未知字段 fail-closed）。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    manifest_version: int = Field(default=1, ge=1, le=1)
    order: int = Field(ge=0)
    name: str
    version: str = Field(min_length=1)
    scenario: str = Field(default="scenario1", min_length=1)
    description: str = Field(min_length=1)
    handler: str
    prompt_version: str = ""
    deterministic: bool = False
    timeout: float = Field(gt=0, le=600)
    max_tokens: int = Field(gt=0)
    required_providers: list[str]
    side_effects: list[str]
    limits: dict[str, int]
    input_schema: dict[str, Any]
    output_schema: dict[str, Any]

    @field_validator("name")
    @classmethod
    def _check_name(cls, v: str) -> str:
        if not _NAME_RE.match(v):
            raise ValueError(f"非法 skill 名称: {v!r}")
        return v

    @field_validator("version")
    @classmethod
    def _check_version(cls, v: str) -> str:
        if not _VERSION_RE.match(v):
            raise ValueError(f"非法版本号 {v!r}（要求 semver，如 1.0.0）")
        return v

    @field_validator("handler")
    @classmethod
    def _check_handler(cls, v: str) -> str:
        if not _HANDLER_RE.match(v):
            raise ValueError(f"非法 handler 名称（必须为模块内 _ 开头的处理器函数）: {v!r}")
        return v

    @field_validator("max_tokens", mode="before")
    @classmethod
    def _check_max_tokens_type(cls, v: Any) -> Any:
        if isinstance(v, bool) or not isinstance(v, int):
            raise ValueError("max_tokens 必须是正整数")
        return v

    @field_validator("limits", mode="before")
    @classmethod
    def _check_limits_type(cls, v: Any) -> Any:
        if not isinstance(v, dict):
            raise ValueError("limits 必须是 mapping（含 max_input_chars/max_output_chars）")
        for key, value in v.items():
            if not isinstance(key, str):
                raise ValueError("limits 的键必须是字符串")
            if isinstance(value, bool) or not isinstance(value, int):
                raise ValueError(f"limits.{key} 必须是正整数")
        return v

    @field_validator("timeout", mode="before")
    @classmethod
    def _check_timeout_type(cls, v: Any) -> Any:
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise ValueError("timeout 必须是数值（秒）")
        return v

    @field_validator("timeout")
    @classmethod
    def _check_timeout(cls, v: float) -> float:
        if not (v > 0):
            raise ValueError("timeout 必须 > 0（秒）")
        return v

    @field_validator("required_providers")
    @classmethod
    def _check_required_providers(cls, v: list[str]) -> list[str]:
        if any(not isinstance(item, str) or not item.strip() for item in v):
            raise ValueError("required_providers 必须是非空字符串数组")
        if len(set(v)) != len(v):
            raise ValueError("required_providers 不允许重复项")
        return v

    @field_validator("side_effects")
    @classmethod
    def _check_side_effects(cls, v: list[str]) -> list[str]:
        if any(not isinstance(item, str) for item in v):
            raise ValueError("side_effects 必须是字符串数组")
        unknown = sorted(set(v) - ALLOWED_SIDE_EFFECTS)
        if unknown:
            raise ValueError(f"side_effects 含未知副作用 {unknown}，允许集合 {sorted(ALLOWED_SIDE_EFFECTS)}")
        if len(set(v)) != len(v):
            raise ValueError("side_effects 不允许重复项")
        return v

    @field_validator("limits")
    @classmethod
    def _check_limits(cls, v: dict[str, int]) -> dict[str, int]:
        for key in REQUIRED_LIMIT_KEYS:
            if key not in v:
                raise ValueError(f"limits 缺少必填键 {key!r}")
        for key, value in v.items():
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                raise ValueError(f"limits.{key} 必须是正整数")
        return v

    @model_validator(mode="after")
    def _check_schemas(self) -> "SkillManifest":
        for key, schema in (("input_schema", self.input_schema), ("output_schema", self.output_schema)):
            check_schema_structure(schema, f"{self.name}.{key}")
            if schema.get("type") != "object":
                raise ManifestError(
                    "MANIFEST_INVALID_SCHEMA", f"{self.name}.{key}: 顶层 type 必须为 object"
                )
        return self


def parse_manifest(text: str, source: str = "<yaml>") -> SkillManifest:
    """从 YAML 文本解析 manifest（危险 tag 先拒绝，再 safe_load + Pydantic）。"""
    data = safe_load_yaml(text, source)
    if not isinstance(data, dict):
        raise ManifestError("MANIFEST_INVALID", f"{source}: manifest 顶层必须是对象")
    try:
        return SkillManifest.model_validate(data)
    except ManifestError:
        raise
    except Exception as exc:  # pydantic.ValidationError 转为 ManifestError
        skill_name = data.get("name") if isinstance(data.get("name"), str) else "<unknown>"
        errs = getattr(exc, "errors", None)
        field_bits: list[str] = []
        if callable(errs):
            try:
                for err in errs():
                    loc = ".".join(str(x) for x in err.get("loc", ())) or "<root>"
                    field_bits.append(f"{loc}: {err.get('msg', 'invalid')}")
            except Exception:
                field_bits = []
        detail = "; ".join(field_bits) if field_bits else str(exc)[:300]
        raise ManifestError(
            "MANIFEST_INVALID",
            f"{source}: skill={skill_name} manifest 字段不合法: {detail[:500]}",
        ) from exc


def load_manifest_file(path: Path) -> SkillManifest:
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError as exc:
        raise ManifestError("MANIFEST_READ_ERROR", f"读取 manifest 失败 {path}: {exc}") from exc
    return parse_manifest(text, str(path))


def load_manifests_dir(directory: Path) -> list[SkillManifest]:
    """加载目录下所有 `*/manifest.yaml`，按 order 升序返回；重复 name/order 拒绝。"""
    directory = Path(directory)
    if not directory.is_dir():
        raise ManifestError("MANIFEST_DIR_MISSING", f"manifest 目录不存在: {directory}")
    files = sorted(directory.glob("*/manifest.yaml"))
    if not files:
        raise ManifestError("MANIFEST_DIR_EMPTY", f"manifest 目录下没有 */manifest.yaml: {directory}")
    manifests: list[SkillManifest] = []
    seen_names: set[str] = set()
    seen_orders: dict[int, str] = {}
    for file in files:
        m = load_manifest_file(file)
        if file.parent.name != m.name:
            raise ManifestError(
                "MANIFEST_NAME_MISMATCH",
                f"{file}: 目录名 {file.parent.name!r} 与 manifest name {m.name!r} 不一致",
            )
        if m.name in seen_names:
            raise ManifestError("MANIFEST_DUPLICATE", f"重复的 skill name: {m.name}")
        if m.order in seen_orders:
            raise ManifestError(
                "MANIFEST_DUPLICATE", f"order={m.order} 冲突: {seen_orders[m.order]} / {m.name}"
            )
        seen_names.add(m.name)
        seen_orders[m.order] = m.name
        manifests.append(m)
    manifests.sort(key=lambda x: (x.order, x.name))
    return manifests


def default_manifest_dir() -> Path:
    return Path(__file__).resolve().parent / "manifests"


def iter_manifest_paths(directory: Path | None = None) -> Iterable[Path]:
    d = directory or default_manifest_dir()
    return sorted(Path(d).glob("*/manifest.yaml"))
