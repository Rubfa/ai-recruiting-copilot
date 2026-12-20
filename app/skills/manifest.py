"""Skill manifest 加载器与确定性 schema 校验（G4）。

契约：
- 每个 Skill 一份 `manifest.json`（`app/skills/manifests/<skill-name>/manifest.json`），
  注册表从 manifest 读取 name/version/description/prompt_version/deterministic/入参出参 schema；
- Skill manifest 全 JSON（不含注释，说明写入 description 字段）；加载只走严格 `json.loads`
  （`object_pairs_hook` 拒绝重复 key、拒绝 NaN/Infinity 等非标准常量、拒绝尾随内容），
  非对象/语法错误/重复 key 一律结构化 `ManifestError`，不执行任何代码；
- 入参/出参校验是确定性代码：支持 JSON Schema 子集
  （type/properties/required/additionalProperties/items/enum/anyOf/minLength/maxLength/minimum/maximum）。
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Iterable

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
# 严格 JSON 加载：拒绝重复 key、尾随内容、NaN/Infinity 等非标准常量
# --------------------------------------------------------------------------- #
def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """`object_pairs_hook`：同一对象内出现重复 key 立即失败（fail-closed）。"""
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ManifestError("JSON_PARSE_ERROR", f"JSON 重复 key: {key!r}")
        result[key] = value
    return result


def _reject_nonstandard_constant(token: str) -> Any:
    """拒绝 JSON 标准之外的字面量（NaN / Infinity / -Infinity）。"""
    raise ManifestError("JSON_PARSE_ERROR", f"JSON 不允许非标准常量: {token!r}")


def strict_json_loads(text: str, source: str = "<json>") -> Any:
    """严格 JSON 入口：拒绝重复 key、尾随内容与非标准常量，统一抛结构化 ManifestError。"""
    try:
        return json.loads(
            text,
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=_reject_nonstandard_constant,
        )
    except ManifestError as exc:
        raise ManifestError(exc.code, f"{source}: {exc.message}") from exc
    except json.JSONDecodeError as exc:
        raise ManifestError(
            "JSON_PARSE_ERROR",
            f"{source}: JSON 解析失败: {exc.msg}（第 {exc.lineno} 行第 {exc.colno} 列）",
        ) from exc
    except (TypeError, ValueError) as exc:
        raise ManifestError("JSON_PARSE_ERROR", f"{source}: JSON 解析失败: {str(exc)[:200]}") from exc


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
    """单个 Skill 的 manifest.json 契约（extra=forbid，未知字段 fail-closed）。"""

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
    # 可选资产哈希（如 resume-extract 的冻结模板 JSON sha256）；为空表示该 Skill 无外部代码资产
    asset_sha256: str = ""

    @field_validator("asset_sha256")
    @classmethod
    def _check_asset_sha256(cls, v: str) -> str:
        if v and not re.fullmatch(r"[0-9a-f]{64}", v):
            raise ValueError("asset_sha256 必须为空或 64 位小写十六进制 sha256")
        return v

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


def parse_manifest(text: str, source: str = "<json>") -> SkillManifest:
    """从 JSON 文本解析 manifest（严格 json.loads + Pydantic）。"""
    data = strict_json_loads(text, source)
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
    """加载目录下所有 `*/manifest.json`，按 order 升序返回；重复 name/order 拒绝。"""
    directory = Path(directory)
    if not directory.is_dir():
        raise ManifestError("MANIFEST_DIR_MISSING", f"manifest 目录不存在: {directory}")
    files = sorted(directory.glob("*/manifest.json"))
    if not files:
        raise ManifestError("MANIFEST_DIR_EMPTY", f"manifest 目录下没有 */manifest.json: {directory}")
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
    return sorted(Path(d).glob("*/manifest.json"))
