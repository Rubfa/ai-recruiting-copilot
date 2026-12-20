"""L3 配置真源访问层（config_items / config_snapshots）与 config-sync 写路径。

口径（P0-G2 / 配置三级缓存架构）：
- config_items 是配置唯一权威，YAML 只作 seed 源；每个 (kind, logical_key) 恰有一行
  is_current=1（部分唯一索引强制），变更即 version+1、旧 current=0、新 current=1；
- config-sync 先全量校验（失败零写库），再在单个事务内写库提交，最后才失效
  L1/L2 与依赖 bundle（先写库后失效；失效失败抛 ConfigInvalidationError 且数据库已提交）；
- 相同内容重复 sync 幂等：不新增版本、不切换 current；
- config_snapshots 只追加（BEFORE UPDATE/DELETE 触发器拒绝），记录运行冻结快照审计；
- 白名单 kind 之外（业务真源/运行态/PII/密钥）一律拒绝进配置缓存。
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping

from app.core.config import (
    ConfigBundle,
    ConfigNotFound,
    load_config,
)
from app.core.db import BUSINESS_SCHEMA, connect_sqlite_sync
from app.core.immutable import thaw
from app.core.redaction import redact_text
from app.domain.models import ConfigSnapshot, utc_now_iso

SEED_ITEMS: tuple[tuple[str, str, str], ...] = (
    ("settings", "global", "settings.yaml"),
    ("rubric", "match_11d", "rubrics/match_11d.yaml"),
    ("questions", "default", "questions.yaml"),
    ("interview", "default", "interview.yaml"),
    # 简历证据 v2：配置第 5 项 taxonomy（默认 5 项 seed）
    ("rubric", "resume_taxonomy", "rubrics/resume_taxonomy.yaml"),
)

# 允许进入配置缓存 / config_items 的 kind 白名单（其余一律拒绝）
CONFIG_KIND_WHITELIST: frozenset[str] = frozenset(
    {"rubric", "questions", "interview", "settings", "core", "persona", "prompt", "skill"}
)

# bundle 由哪些配置项组成（M0 仅 scene1；读当前版本时单事务取一致快照，无半新半旧）
BUNDLE_SPECS: dict[str, tuple[str, ...]] = {
    "scene1": (
        "settings:global",
        "rubric:match_11d",
        "questions:default",
        "interview:default",
        "rubric:resume_taxonomy",
    ),
}

def persona_bundle_spec(persona_id: str) -> tuple[str, ...]:
    """场景二 persona bundle 的配置项组成：core:interview + persona:<persona_id> + settings:global。

    bundle 另外由 runtime_cache 纳入 5 个面试 Prompt 的版本+sha256（见 prompt_bundle_objects）；
    Prompt 不写入 config_items（默认 SEED_ITEMS 现为 5 项：scene1 配置 + 简历 taxonomy）。
    """
    return ("core:interview", f"persona:{persona_id}", "settings:global")


def invalidated_bundle_keys(*, include_interview_assets: bool = False) -> tuple[str, ...]:
    """config-sync 需要失效的依赖 bundle key 列表（默认仅 M0 scene1）。"""
    keys = [f"bundle:{name}" for name in sorted(BUNDLE_SPECS)]
    if include_interview_assets:
        from app.core.personas import PERSONA_IDS

        keys.extend(f"bundle:persona:{pid}" for pid in PERSONA_IDS)
    return tuple(keys)


SNAPSHOT_SCOPES: frozenset[str] = frozenset({"match", "interview", "eval"})

# 配置对象 key 的安全格式（禁止路径穿越 / 分隔符 / NUL）
LOGICAL_KEY_MAX_LEN = 128


class ConfigStoreError(RuntimeError):
    """配置存储访问错误。"""


# 兼容：ConfigNotFound 统一为 app.core.config.ConfigNotFound（ConfigError 子类 + fail-closed）
_ = ConfigNotFound


class ConfigSyncError(ConfigStoreError):
    """config-sync 失败（校验/写库/失效）；数据库事务在写库阶段失败时已回滚。"""


class ConfigInvalidationError(ConfigSyncError):
    """写库已提交，但缓存失效失败；需重试 config-sync 收敛（幂等）。"""


class ConfigNotCacheableError(ConfigStoreError):
    """试图把白名单之外的对象（业务真源/运行态/PII/密钥）放入配置缓存。"""


def _canonical_json(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def compute_bundle_hash(items_hash: Mapping[str, str]) -> str:
    """bundle 内容哈希：任一依赖 sha256 变化必变，同内容稳定。"""
    return _sha256_text(_canonical_json({k: items_hash[k] for k in sorted(items_hash)}))


def compute_snapshot_hash(
    versions: Mapping[str, int | str], items_hash: Mapping[str, str]
) -> str:
    """快照哈希：版本集合任一变化或依赖 hash 变化必变。"""
    payload = {
        k: {"version": str(versions[k]), "sha256": items_hash[k]}
        for k in sorted(items_hash)
        if k in versions
    }
    return _sha256_text(_canonical_json(payload))


def item_key(kind: str, logical_key: str) -> str:
    return f"{kind}:{logical_key}"


@dataclass(frozen=True)
class ConfigRow:
    kind: str
    logical_key: str
    version: int
    value: dict[str, Any]
    value_json: str
    sha256: str
    schema_version: int
    is_current: bool
    updated_at: str

    @property
    def key(self) -> str:
        return f"{self.kind}:{self.logical_key}"


@dataclass(frozen=True)
class PreparedItem:
    kind: str
    logical_key: str
    key: str
    value_json: str
    sha256: str
    config_version: str
    schema_version: int = 1


@dataclass(frozen=True)
class ItemSyncStatus:
    kind: str
    logical_key: str
    key: str
    action: str  # 同步动作：inserted（新插入）/ updated（更新）/ unchanged（未变化）
    version: int
    previous_version: int | None
    sha256: str
    config_version: str = "0"

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "logical_key": self.logical_key,
            "key": self.key,
            "action": self.action,
            "version": self.version,
            "previous_version": self.previous_version,
            "sha256": self.sha256,
            "config_version": self.config_version,
        }


@dataclass(frozen=True)
class SyncResult:
    items: tuple[ItemSyncStatus, ...]
    invalidated_keys: tuple[str, ...]
    bundle_hash: str
    snapshot: ConfigSnapshot
    changed: bool
    db_path: str
    audit_snapshot_id: str = ""

    @property
    def item_list(self) -> list[ItemSyncStatus]:
        return list(self.items)

    def to_dict(self) -> dict[str, Any]:
        return {
            "changed": self.changed,
            "db_path": self.db_path,
            "bundle_hash": self.bundle_hash,
            "invalidated_keys": list(self.invalidated_keys),
            "audit_snapshot_id": self.audit_snapshot_id,
            "snapshot": {
                "versions": dict(self.snapshot.versions),
                "bundle_hash": self.snapshot.bundle_hash,
                "items_hash": dict(self.snapshot.items_hash),
            },
            "items": [it.to_dict() for it in self.items],
        }


def _bundle_to_items(bundle: ConfigBundle) -> list[PreparedItem]:
    mapping: dict[str, dict[str, Any]] = {
        "settings.yaml": bundle.settings,
        "rubrics/match_11d.yaml": bundle.rubric,
        "questions.yaml": bundle.questions,
        "interview.yaml": bundle.interview,
        "rubrics/resume_taxonomy.yaml": bundle.taxonomy,
    }
    items: list[PreparedItem] = []
    for kind, logical_key, rel in SEED_ITEMS:
        obj = mapping[rel]
        plain = thaw(obj)
        value_json = _canonical_json(plain)
        items.append(
            PreparedItem(
                kind=kind,
                logical_key=logical_key,
                key=item_key(kind, logical_key),
                value_json=value_json,
                sha256=_sha256_text(value_json),
                config_version=str(plain.get("version", "0")) if isinstance(plain, dict) else "0",
            )
        )
    return items


def _interview_assets_to_items(root: str | Path | None) -> list[PreparedItem]:
    """准备场景二人设资产配置项：core:interview + 白名单 persona:<id>。

    任何角色包缺失/未知/被篡改都会在写库前抛 PersonaError（fail-closed）。
    """
    from app.core.personas import (
        core_item_value,
        load_persona_assets,
        persona_item_value,
    )

    core, packages = load_persona_assets(root)
    items: list[PreparedItem] = []

    def _add(kind: str, logical_key: str, value: dict[str, Any], config_version: str) -> None:
        value_json = _canonical_json(value)
        items.append(
            PreparedItem(
                kind=kind,
                logical_key=logical_key,
                key=item_key(kind, logical_key),
                value_json=value_json,
                sha256=_sha256_text(value_json),
                config_version=config_version,
            )
        )

    _add("core", "interview", core_item_value(core), core.version)
    for pid in sorted(packages):
        pkg = packages[pid]
        _add("persona", pid, persona_item_value(pkg), pkg.version)
    return items


def prepare_items(
    root: str | Path | None = None,
    *,
    include_interview_assets: bool = False,
) -> tuple[list[PreparedItem], str]:
    """从 YAML seed 全量校验并准备待写配置项（任何非法抛 ConfigError，零 DB 写）。

    include_interview_assets=True 时才纳入场景二人设资产（core/persona）；
    默认 False 保持 scene1 的 5 项契约（含简历 taxonomy）不变。
    """
    bundle = load_config(root)
    items = _bundle_to_items(bundle)
    if include_interview_assets:
        items.extend(_interview_assets_to_items(root))
    items_hash = {it.key: it.sha256 for it in items}
    return items, compute_bundle_hash(items_hash)


def _row_from_sqlite(row: sqlite3.Row) -> ConfigRow:
    try:
        value = json.loads(row["value_json"])
    except (TypeError, json.JSONDecodeError) as exc:  # pragma: no cover - 防御性
        raise ConfigStoreError(
            f"config_items 行损坏：{row['kind']}:{row['logical_key']} v{row['version']}"
        ) from exc
    if not isinstance(value, dict):
        raise ConfigStoreError(
            f"config_items 值必须为 JSON object：{row['kind']}:{row['logical_key']} v{row['version']}"
        )
    return ConfigRow(
        kind=str(row["kind"]),
        logical_key=str(row["logical_key"]),
        version=int(row["version"]),
        value=value,
        value_json=str(row["value_json"]),
        sha256=str(row["sha256"]),
        schema_version=int(row["schema_version"]),
        is_current=bool(row["is_current"]),
        updated_at=str(row["updated_at"]),
    )


class ConfigStore:
    """SQLite 配置真源访问层（同步；每次操作独立连接，线程安全）。"""

    def __init__(self, db_path: str | Path, *, busy_timeout_ms: int = 5000) -> None:
        self.db_path = str(db_path)
        self.busy_timeout_ms = int(busy_timeout_ms)

    # ------------------------------------------------------------------ #
    # 连接 / schema
    # ------------------------------------------------------------------ #
    def _connect(self) -> sqlite3.Connection:
        conn = connect_sqlite_sync(self.db_path, self.busy_timeout_ms)
        conn.executescript(BUSINESS_SCHEMA)
        conn.commit()
        return conn

    # ------------------------------------------------------------------ #
    # 读
    # ------------------------------------------------------------------ #
    def get_current(self, kind: str, logical_key: str) -> ConfigRow | None:
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT * FROM config_items WHERE kind=? AND logical_key=? AND is_current=1",
                (kind, logical_key),
            ).fetchone()
            return _row_from_sqlite(row) if row is not None else None
        finally:
            conn.close()

    def get_version(self, kind: str, logical_key: str, version: int) -> ConfigRow | None:
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT * FROM config_items WHERE kind=? AND logical_key=? AND version=?",
                (kind, logical_key, int(version)),
            ).fetchone()
            return _row_from_sqlite(row) if row is not None else None
        finally:
            conn.close()

    def list_current(self) -> list[ConfigRow]:
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT * FROM config_items WHERE is_current=1 ORDER BY kind, logical_key"
            ).fetchall()
            return [_row_from_sqlite(r) for r in rows]
        finally:
            conn.close()

    def list_versions(self, kind: str, logical_key: str) -> list[ConfigRow]:
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT * FROM config_items WHERE kind=? AND logical_key=? ORDER BY version",
                (kind, logical_key),
            ).fetchall()
            return [_row_from_sqlite(r) for r in rows]
        finally:
            conn.close()

    def read_current_many(self, keys: Iterable[str]) -> dict[str, ConfigRow]:
        """在单个只读事务内读取多个 key 的当前版本（保证一致快照，无半新半旧）。"""
        parsed: list[tuple[str, str, str]] = []
        for key in dict.fromkeys(keys):
            if ":" not in key:
                raise ConfigStoreError(f"非法配置 key: {key!r}")
            kind, logical_key = key.split(":", 1)
            parsed.append((key, kind, logical_key))
        conn = self._connect()
        try:
            conn.execute("BEGIN")
            out: dict[str, ConfigRow] = {}
            for key, kind, logical_key in parsed:
                row = conn.execute(
                    "SELECT * FROM config_items WHERE kind=? AND logical_key=? AND is_current=1",
                    (kind, logical_key),
                ).fetchone()
                if row is not None:
                    out[key] = _row_from_sqlite(row)
            conn.commit()
            return out
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    # ------------------------------------------------------------------ #
    # 写（config-sync 事务）
    # ------------------------------------------------------------------ #
    def apply_sync(
        self,
        items: Iterable[PreparedItem],
        *,
        now: str | None = None,
        bundle_hash: str | None = None,
    ) -> tuple[list[ItemSyncStatus], str]:
        """在单个事务内应用配置：新增 v1 / 相同跳过 / 变更 version+1。

        返回 (状态列表, 审计快照 id)。审计快照仅在有变更时写入 config_snapshots。
        任何异常都会回滚事务（不写库、不切 current）。
        """
        ts = now or utc_now_iso()
        ordered = list(items)
        conn = self._connect()
        statuses: list[ItemSyncStatus] = []
        changed = False
        try:
            conn.execute("BEGIN IMMEDIATE")
            for it in ordered:
                cur = conn.execute(
                    "SELECT version, sha256 FROM config_items "
                    "WHERE kind=? AND logical_key=? AND is_current=1",
                    (it.kind, it.logical_key),
                ).fetchone()
                if cur is None:
                    new_version = 1
                    conn.execute(
                        """INSERT INTO config_items
                        (kind, logical_key, version, value_json, sha256, schema_version, is_current, updated_at)
                        VALUES (?,?,?,?,?,?,1,?)""",
                        (
                            it.kind, it.logical_key, new_version, it.value_json, it.sha256,
                            it.schema_version, ts,
                        ),
                    )
                    statuses.append(
                        ItemSyncStatus(
                            kind=it.kind, logical_key=it.logical_key, key=it.key,
                            action="inserted", version=new_version, previous_version=None,
                            sha256=it.sha256, config_version=it.config_version,
                        )
                    )
                    changed = True
                    continue
                current_version = int(cur["version"])
                if str(cur["sha256"]) == it.sha256:
                    statuses.append(
                        ItemSyncStatus(
                            kind=it.kind, logical_key=it.logical_key, key=it.key,
                            action="unchanged", version=current_version,
                            previous_version=current_version, sha256=it.sha256,
                            config_version=it.config_version,
                        )
                    )
                    continue
                new_version = current_version + 1
                conn.execute(
                    "UPDATE config_items SET is_current=0 WHERE kind=? AND logical_key=? AND is_current=1",
                    (it.kind, it.logical_key),
                )
                conn.execute(
                    """INSERT INTO config_items
                    (kind, logical_key, version, value_json, sha256, schema_version, is_current, updated_at)
                    VALUES (?,?,?,?,?,?,1,?)""",
                    (
                        it.kind, it.logical_key, new_version, it.value_json, it.sha256,
                        it.schema_version, ts,
                    ),
                )
                statuses.append(
                    ItemSyncStatus(
                        kind=it.kind, logical_key=it.logical_key, key=it.key,
                        action="updated", version=new_version, previous_version=current_version,
                        sha256=it.sha256, config_version=it.config_version,
                    )
                )
                changed = True

            items_hash = {it.key: it.sha256 for it in ordered}
            actual_bundle_hash = bundle_hash or compute_bundle_hash(items_hash)
            versions = {st.key: st.version for st in statuses}
            audit_snapshot_id = ""
            if changed:
                audit_snapshot_id = (
                    f"snap:config-sync:v{sum(versions.values())}:{actual_bundle_hash[:12]}"
                )
                conn.execute(
                    """INSERT INTO config_snapshots
                    (snapshot_id, scope, ref_id, versions_json, bundle_hash, created_at)
                    VALUES (?,?,?,?,?,?)""",
                    (
                        audit_snapshot_id, "eval", "config-sync",
                        _canonical_json({k: str(v) for k, v in versions.items()}),
                        actual_bundle_hash, ts,
                    ),
                )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
        return statuses, audit_snapshot_id

    def record_snapshot(
        self,
        scope: str,
        ref_id: str,
        *,
        versions: Mapping[str, int | str],
        bundle_hash: str,
        snapshot_id: str | None = None,
    ) -> str:
        """追加一条运行冻结快照审计（只插入，不更新；同 id 重复插入由 PK 拒绝）。"""
        if scope not in SNAPSHOT_SCOPES:
            raise ConfigStoreError(f"非法快照 scope: {scope!r}")
        if not isinstance(ref_id, str) or not ref_id.strip():
            raise ConfigStoreError("快照 ref_id 不能为空")
        sid = snapshot_id or f"snap:{scope}:{uuid.uuid4().hex[:16]}"
        conn = self._connect()
        try:
            conn.execute(
                """INSERT INTO config_snapshots
                (snapshot_id, scope, ref_id, versions_json, bundle_hash, created_at)
                VALUES (?,?,?,?,?,?)""",
                (
                    sid, scope, ref_id,
                    _canonical_json({k: str(v) for k, v in versions.items()}),
                    bundle_hash, utc_now_iso(),
                ),
            )
            conn.commit()
            return sid
        finally:
            conn.close()

    def get_snapshot(self, snapshot_id: str) -> dict[str, Any] | None:
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT * FROM config_snapshots WHERE snapshot_id=?", (snapshot_id,)
            ).fetchone()
            if row is None:
                return None
            d = dict(row)
            d["versions"] = json.loads(d.pop("versions_json"))
            return d
        finally:
            conn.close()


def _resolve_db_path(db_path: str | Path | None) -> Path:
    if db_path is not None:
        return Path(db_path)
    from app.core.settings import load_settings

    return load_settings().business_db_path


def sync_config(
    root: str | Path | None = None,
    *,
    db_path: str | Path | None = None,
    store: ConfigStore | None = None,
    cache: Any = None,
    now: str | None = None,
    include_interview_assets: bool = False,
) -> SyncResult:
    """config-sync 唯一写入口：校验 → 写库提交 → 失效缓存（先写库后失效）。

    include_interview_assets=True 时同时同步场景二人设资产（core + persona），
    并失效 persona bundle；默认 False 仅同步 M0 的 4 份 YAML 与 scene1 bundle。

    - 校验失败（非法 YAML/schema/密钥）抛 ConfigError，不写库、不切 current；
    - 写库成功后才调用 cache.invalidate(keys)；失效失败抛 ConfigInvalidationError，
      数据库已提交且 keys 幂等，重跑 config-sync 可收敛；
    - 即使本次 unchanged 也会失效 L1/L2 对应 key 与依赖 bundle（收敛上次失效失败）。
    """
    if root is None:
        from app.core.settings import load_settings

        root = load_settings().config_dir
    items, bundle_hash = prepare_items(root, include_interview_assets=include_interview_assets)
    target_db = Path(store.db_path) if store is not None else _resolve_db_path(db_path)
    config_store = store or ConfigStore(target_db)
    try:
        statuses, audit_id = config_store.apply_sync(items, now=now, bundle_hash=bundle_hash)
    except ConfigSyncError:
        raise
    except Exception as exc:
        raise ConfigSyncError(f"config-sync 写库失败（事务已回滚）: {redact_text(str(exc))}") from exc

    versions = {st.key: str(st.version) for st in statuses}
    items_hash = {st.key: st.sha256 for st in statuses}
    snapshot = ConfigSnapshot(
        versions=versions,
        bundle_hash=bundle_hash,
        items_hash=items_hash,
    )
    keys = [it.key for it in items] + list(
        invalidated_bundle_keys(include_interview_assets=include_interview_assets)
    )
    if cache is not None:
        try:
            cache.invalidate(keys)
        except Exception as exc:
            raise ConfigInvalidationError(
                "写库已提交但缓存失效失败（需重试 config-sync 收敛）: "
                + redact_text(str(exc))
            ) from exc
    return SyncResult(
        items=tuple(statuses),
        invalidated_keys=tuple(keys),
        bundle_hash=bundle_hash,
        snapshot=snapshot,
        changed=any(st.action != "unchanged" for st in statuses),
        db_path=str(target_db),
        audit_snapshot_id=audit_id,
    )


def record_config_snapshot(store: ConfigStore, scope: str, ref_id: str, snapshot: ConfigSnapshot) -> str:
    """记录一次运行冻结快照（跑前调用；snapshot 不可变）。"""
    return store.record_snapshot(
        scope,
        ref_id,
        versions=dict(snapshot.versions),
        bundle_hash=snapshot.bundle_hash,
    )


__all__ = [
    "BUNDLE_SPECS",
    "CONFIG_KIND_WHITELIST",
    "ConfigInvalidationError",
    "ConfigNotCacheableError",
    "ConfigNotFound",
    "ConfigRow",
    "ConfigStore",
    "ConfigStoreError",
    "ConfigSyncError",
    "ItemSyncStatus",
    "PreparedItem",
    "SEED_ITEMS",
    "SNAPSHOT_SCOPES",
    "SyncResult",
    "compute_bundle_hash",
    "compute_snapshot_hash",
    "item_key",
    "prepare_items",
    "record_config_snapshot",
    "sync_config",
]
