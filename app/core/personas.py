"""场景二面试官人设（E 方案）资产加载、白名单校验与确定性装配。

规则（MODULE_DESIGN Mod-07）：
- 白名单 3 角色：strict_tech_director / friendly_hr / structured_hiring_manager；
- 核心不变量 interview_core.md + persona.md + methodology.md + 锁定声明，
  按固定顺序拼接，确定性生成 prompt 文本与 sha256(prompt) 作为 prompt_hash；
- 未知角色、缺失角色包、清单/文件被篡改、白名单外目录一律 fail-closed；
- 人格只允许注入 compose_reply（及开场/收尾措辞），判断类 Skill 不读本模块。
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from app.core.config import DEFAULT_CONFIG_DIR, load_config

CORE_FILE = "interview_core.md"
PERSONAS_DIR = "personas"
CORE_VERSION = "1.0.0"
# 人设白名单（与 config/interview.yaml personas_whitelist 双重校验）
PERSONA_IDS: tuple[str, ...] = (
    "strict_tech_director",
    "friendly_hr",
    "structured_hiring_manager",
)
_PERSONA_ID_RE = re.compile(r"^[a-z][a-z0-9_]*$")
# 角色包版本必须是严格语义化版本 x.y.z（禁止前导零/预发布/空白/非字符串）
_PERSONA_VERSION_RE = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")
# 场景二 5 个面试 Prompt 模板名（纳入 bundle:persona:<id> 的版本+sha256；不写入 config_items）
INTERVIEW_PROMPT_NAMES: tuple[str, ...] = (
    "interview_answer_analyze",
    "interview_turn_plan",
    "interview_compose_reply",
    "interview_answer_evaluate",
    "interview_report",
)
_PERSONA_FILES = ("persona.md", "methodology.md")
_MANIFEST_REQUIRED = ("persona_id", "label", "version", "status", "files")
_MANIFEST_ALLOWED = set(_MANIFEST_REQUIRED) | {"description"}


class PersonaError(ValueError):
    """人设资产非法 / 缺失 / 被篡改（fail-closed，不取默认值）。"""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(f"{code}: {message}")


@dataclass(frozen=True)
class CorePrompt:
    """核心不变量文本（只读）。"""

    version: str
    content: str
    sha256: str


@dataclass(frozen=True)
class PersonaPackage:
    """一个已校验的人设包（装配后 prompt 与真实哈希）。"""

    persona_id: str
    label: str
    version: str
    persona_md: str
    methodology_md: str
    manifest: dict[str, Any]
    prompt: str
    prompt_hash: str
    core_version: str = CORE_VERSION

    def snapshot(self) -> dict[str, Any]:
        """写进 interviews.state_json / interview_reports 的锁角快照。"""
        return {
            "persona_id": self.persona_id,
            "label": self.label,
            "persona_version": self.version,
            "prompt_hash": self.prompt_hash,
            "persona_locked": True,
            "prompt": self.prompt,
            "manifest": dict(self.manifest),
        }


def _resolve_root(root: str | Path | None) -> Path:
    return Path(root) if root is not None else DEFAULT_CONFIG_DIR


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def assemble_interview_prompt(core_md: str, persona_md: str, methodology_md: str, label: str) -> str:
    """确定性装配：core + persona + methodology + 锁角声明（顺序固定、无随机）。"""
    lock_line = f"本场面试官人设锁定：{label}，中途不得更换。"
    return "\n\n---\n\n".join(
        [
            core_md.strip(),
            persona_md.strip(),
            methodology_md.strip(),
            lock_line,
        ]
    ) + "\n"


def load_core(root: str | Path | None = None) -> CorePrompt:
    """读取 interview_core.md；缺失/空/非 UTF-8 直接 fail-closed。"""
    base = _resolve_root(root)
    path = base / CORE_FILE
    if not path.is_file():
        raise PersonaError("PERSONA_CORE_MISSING", f"缺少人设核心不变量文件: {CORE_FILE}")
    try:
        raw = path.read_bytes()
        content = raw.decode("utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise PersonaError("PERSONA_CORE_INVALID", f"{CORE_FILE} 无法读取或不是 UTF-8: {type(exc).__name__}") from exc
    if not content.strip():
        raise PersonaError("PERSONA_CORE_INVALID", f"{CORE_FILE} 不能为空")
    return CorePrompt(version=CORE_VERSION, content=content, sha256=hashlib.sha256(raw).hexdigest())


def _whitelist(root: Path) -> tuple[str, ...]:
    """从 interview.yaml 读取白名单，并与代码内置白名单交叉校验。"""
    try:
        bundle = load_config(root)
    except Exception as exc:  # noqa: BLE001 - 配置非法统一转人设错误码
        raise PersonaError("PERSONA_CONFIG_INVALID", f"读取 interview.yaml 失败: {type(exc).__name__}") from exc
    raw = bundle.interview.get("personas_whitelist")
    if not isinstance(raw, (list, tuple)) or not raw:
        raise PersonaError("PERSONA_WHITELIST_INVALID", "interview.yaml 缺少 personas_whitelist")
    out = tuple(str(x) for x in raw)
    unknown = [x for x in out if x not in PERSONA_IDS]
    if unknown or len(set(out)) != len(out):
        raise PersonaError("PERSONA_WHITELIST_INVALID", f"白名单含未知或重复角色: {unknown}")
    missing = [x for x in PERSONA_IDS if x not in out]
    if missing:
        raise PersonaError("PERSONA_WHITELIST_INVALID", f"白名单缺少已注册角色: {missing}")
    return out


def _load_manifest(path: Path, rel: str) -> dict[str, Any]:
    if not path.is_file():
        raise PersonaError("PERSONA_MANIFEST_MISSING", f"缺少角色清单: {rel}")

    def _no_dup(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        seen: dict[str, Any] = {}
        for k, v in pairs:
            if k in seen:
                raise PersonaError("PERSONA_MANIFEST_INVALID", f"{rel} 含重复 key: {k}")
            seen[k] = v
        return seen

    try:
        raw = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_no_dup)
    except PersonaError:
        raise
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise PersonaError("PERSONA_MANIFEST_INVALID", f"{rel} 不是合法 JSON: {type(exc).__name__}") from exc
    if not isinstance(raw, dict):
        raise PersonaError("PERSONA_MANIFEST_INVALID", f"{rel} 顶层必须为对象")
    missing = [k for k in _MANIFEST_REQUIRED if k not in raw]
    extra = sorted(set(raw) - _MANIFEST_ALLOWED)
    if missing or extra:
        raise PersonaError(
            "PERSONA_MANIFEST_INVALID", f"{rel} 字段缺失 {missing} 或多余 {extra}"
        )
    return raw


def load_persona(
    persona_id: str,
    root: str | Path | None = None,
    *,
    whitelist: tuple[str, ...] | None = None,
) -> PersonaPackage:
    """加载并校验单个角色包；任何异常均抛 PersonaError（fail-closed）。"""
    base = _resolve_root(root)
    wl = whitelist if whitelist is not None else _whitelist(base)
    if not isinstance(persona_id, str) or not _PERSONA_ID_RE.fullmatch(persona_id) or persona_id not in wl:
        raise PersonaError("PERSONA_UNKNOWN", f"未知人设: {persona_id!r}；白名单: {list(wl)}")
    core = load_core(base)
    pdir = base / PERSONAS_DIR / persona_id
    rel_dir = f"{PERSONAS_DIR}/{persona_id}"
    if not pdir.is_dir():
        raise PersonaError("PERSONA_PACKAGE_MISSING", f"缺少角色包目录: {rel_dir}")
    manifest = _load_manifest(pdir / "manifest.json", f"{rel_dir}/manifest.json")
    if manifest.get("persona_id") != persona_id:
        raise PersonaError(
            "PERSONA_MANIFEST_INVALID",
            f"{rel_dir}/manifest.json persona_id 与目录不一致: {manifest.get('persona_id')!r}",
        )
    if manifest.get("status") != "active":
        raise PersonaError("PERSONA_MANIFEST_INVALID", f"{rel_dir} status 非 active: {manifest.get('status')!r}")
    label = manifest.get("label")
    version = manifest.get("version")
    if not isinstance(label, str) or not label.strip():
        raise PersonaError("PERSONA_MANIFEST_INVALID", f"{rel_dir} label 必须为非空字符串")
    if not isinstance(version, str) or not _PERSONA_VERSION_RE.fullmatch(version):
        raise PersonaError(
            "PERSONA_MANIFEST_INVALID",
            f"{rel_dir} version 必须为严格语义化版本 x.y.z（收到 {version!r}）",
        )
    files = manifest.get("files")
    if not isinstance(files, dict) or set(files) != set(_PERSONA_FILES):
        raise PersonaError(
            "PERSONA_MANIFEST_INVALID", f"{rel_dir} files 必须恰含 {list(_PERSONA_FILES)}"
        )
    texts: dict[str, str] = {}
    for name in _PERSONA_FILES:
        expected = files.get(name)
        if not isinstance(expected, str) or not re.fullmatch(r"[0-9a-f]{64}", expected):
            raise PersonaError("PERSONA_MANIFEST_INVALID", f"{rel_dir} files.{name} 必须为 sha256 hex")
        fpath = pdir / name
        if not fpath.is_file():
            raise PersonaError("PERSONA_PACKAGE_MISSING", f"缺少角色包文件: {rel_dir}/{name}")
        raw = fpath.read_bytes()
        actual = hashlib.sha256(raw).hexdigest()
        if actual != expected:
            raise PersonaError(
                "PERSONA_TAMPERED", f"{rel_dir}/{name} 与 manifest 声明哈希不一致（检测到篡改）"
            )
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise PersonaError("PERSONA_PACKAGE_INVALID", f"{rel_dir}/{name} 不是 UTF-8") from exc
        if not text.strip():
            raise PersonaError("PERSONA_PACKAGE_INVALID", f"{rel_dir}/{name} 不能为空")
        texts[name] = text
    prompt = assemble_interview_prompt(core.content, texts["persona.md"], texts["methodology.md"], label.strip())
    return PersonaPackage(
        persona_id=persona_id,
        label=label.strip(),
        version=version,
        persona_md=texts["persona.md"],
        methodology_md=texts["methodology.md"],
        manifest=manifest,
        prompt=prompt,
        prompt_hash=_sha256_text(prompt),
        core_version=core.version,
    )


def load_persona_assets(
    root: str | Path | None = None,
) -> tuple[CorePrompt, dict[str, PersonaPackage]]:
    """全量校验：白名单内角色必须全部存在且合法，白名单外角色目录一律拒绝。"""
    base = _resolve_root(root)
    core = load_core(base)
    wl = _whitelist(base)
    pdir = base / PERSONAS_DIR
    if not pdir.is_dir():
        raise PersonaError("PERSONA_PACKAGE_MISSING", f"缺少角色目录: {PERSONAS_DIR}/")
    entries = sorted(p.name for p in pdir.iterdir() if p.is_dir())
    extra = [e for e in entries if e not in wl]
    missing = [pid for pid in wl if pid not in entries]
    if extra:
        raise PersonaError("PERSONA_UNKNOWN", f"白名单外的角色目录被拒绝: {extra}")
    if missing:
        raise PersonaError("PERSONA_PACKAGE_MISSING", f"白名单角色缺少目录: {missing}")
    packages = {pid: load_persona(pid, base, whitelist=wl) for pid in wl}
    return core, packages


def persona_prompt_hash(persona_id: str, root: str | Path | None = None) -> str:
    """返回真实装配 prompt 的 sha256（64 位 hex），可复现。"""
    return load_persona(persona_id, root).prompt_hash


def persona_snapshot(persona_id: str, root: str | Path | None = None) -> dict[str, Any]:
    return load_persona(persona_id, root).snapshot()


def core_item_value(core: CorePrompt) -> dict[str, Any]:
    """config_items(kind=core, logical_key=interview) 的 JSON 值。"""
    return {
        "version": core.version,
        "content": core.content,
        "sha256": core.sha256,
    }


def persona_item_value(pkg: PersonaPackage) -> dict[str, Any]:
    """config_items(kind=persona, logical_key=<persona_id>) 的 JSON 值。"""
    return {
        "persona_id": pkg.persona_id,
        "label": pkg.label,
        "version": pkg.version,
        "status": "active",
        "manifest": pkg.manifest,
        "persona_md": pkg.persona_md,
        "methodology_md": pkg.methodology_md,
        "prompt": pkg.prompt,
        "prompt_hash": pkg.prompt_hash,
        "core_version": pkg.core_version,
    }


def load_persona_from_bundle(bundle: Any) -> PersonaPackage:
    """从冻结的 persona bundle（core:interview + persona:<id> + settings:global）还原并复算哈希。"""
    if not isinstance(getattr(bundle, "name", None), str) or not bundle.name.startswith("persona:"):
        raise PersonaError("PERSONA_BUNDLE_INVALID", "bundle 名必须为 persona:<id>")
    pid = bundle.name.split(":", 1)[1]
    if pid not in PERSONA_IDS:
        raise PersonaError("PERSONA_UNKNOWN", f"bundle 含未知人设: {pid!r}")
    core_obj = bundle.get("core:interview")
    p_obj = bundle.get(f"persona:{pid}")
    if core_obj is None or p_obj is None:
        raise PersonaError("PERSONA_BUNDLE_INVALID", "persona bundle 缺少 core 或 persona 配置项")
    core_val = core_obj.value
    p_val = p_obj.value
    if not isinstance(core_val, Mapping) or not isinstance(p_val, Mapping):
        raise PersonaError("PERSONA_BUNDLE_INVALID", "persona bundle 配置项值必须为对象")
    core_content = core_val.get("content")
    if not isinstance(core_content, str) or not core_content.strip():
        raise PersonaError("PERSONA_TAMPERED", "persona bundle 缺少 core:interview 内容")
    if _sha256_text(core_content) != core_val.get("sha256"):
        raise PersonaError("PERSONA_TAMPERED", "core:interview 内容与声明 sha256 不一致")
    if p_val.get("persona_id") != pid or p_val.get("status") != "active":
        raise PersonaError("PERSONA_TAMPERED", "persona 配置项身份或状态非法")
    manifest = p_val.get("manifest")
    persona_md = p_val.get("persona_md")
    methodology_md = p_val.get("methodology_md")
    label = p_val.get("label")
    version = p_val.get("version")
    prompt = p_val.get("prompt")
    prompt_hash = p_val.get("prompt_hash")
    if not all(isinstance(x, str) and x.strip() for x in (persona_md, methodology_md, label, version, prompt_hash)):
        raise PersonaError("PERSONA_BUNDLE_INVALID", "persona 配置项字段缺失")
    if not isinstance(version, str) or not _PERSONA_VERSION_RE.fullmatch(version):
        raise PersonaError("PERSONA_BUNDLE_INVALID", "persona 配置项 version 必须为严格语义化版本 x.y.z")
    if not isinstance(manifest, dict) or manifest.get("persona_id") != pid:
        raise PersonaError("PERSONA_TAMPERED", "persona manifest 非法")
    if manifest.get("label") != label or manifest.get("version") != version:
        raise PersonaError("PERSONA_TAMPERED", "persona label/version 与 manifest 不一致")
    files = manifest.get("files")
    if not isinstance(files, dict) or set(files) != set(_PERSONA_FILES):
        raise PersonaError("PERSONA_TAMPERED", "persona manifest.files 非法")
    for name, text in (("persona.md", persona_md), ("methodology.md", methodology_md)):
        if hashlib.sha256(text.encode("utf-8")).hexdigest() != files.get(name):
            raise PersonaError("PERSONA_TAMPERED", f"persona {name} 哈希不匹配")
    expected_prompt = assemble_interview_prompt(core_content, persona_md, methodology_md, label.strip())
    expected_hash = _sha256_text(expected_prompt)
    if prompt != expected_prompt or prompt_hash != expected_hash:
        raise PersonaError("PERSONA_TAMPERED", "persona prompt 或 prompt_hash 与装配结果不一致")
    return PersonaPackage(
        persona_id=pid,
        label=label.strip(),
        version=version,
        persona_md=persona_md,
        methodology_md=methodology_md,
        manifest=dict(manifest),
        prompt=expected_prompt,
        prompt_hash=expected_hash,
        core_version=str(core_val.get("version") or CORE_VERSION),
    )


__all__ = [
    "CORE_FILE",
    "CORE_VERSION",
    "INTERVIEW_PROMPT_NAMES",
    "PERSONA_IDS",
    "PERSONAS_DIR",
    "CorePrompt",
    "PersonaError",
    "PersonaPackage",
    "assemble_interview_prompt",
    "core_item_value",
    "load_core",
    "load_persona",
    "load_persona_assets",
    "load_persona_from_bundle",
    "persona_item_value",
    "persona_prompt_hash",
    "persona_snapshot",
]
