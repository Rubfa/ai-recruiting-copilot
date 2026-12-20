"""SQLite 业务库（独立于 LangGraph checkpointer 库）。

约定（R-09 / P0-G1-4 / P0-G2）：
- 业务库 data/recruit.sqlite 与 checkpointer 库 data/checkpoints.sqlite 分库；
- 两库均开启 WAL + busy_timeout；业务库连接开启 PRAGMA foreign_keys=ON；
- 所有写操作幂等：HR 决策按 decision_id 幂等、outbox 按 event_id 幂等、题单锁版后不可覆盖；
- 通知类副作用走 outbox（先落库后投递），kill→resume 不重复通知；
- 配置表 config_items（唯一权威，is_current=1 部分唯一索引）/ config_snapshots（只追加审计）；
- 保留原有 5 表（screening_runs / match_reports / hr_decisions / question_sets / outbox）
  的 API 兼容，同时落地冻结数据模型其余业务表。
"""
from __future__ import annotations

import asyncio
import functools
import hashlib
import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import aiosqlite

from app.domain.enums import QuestionSetStatus
from app.domain.models import HRDecisionRecord, utc_now_iso

BUSINESS_TABLES: tuple[str, ...] = (
    "documents",
    "jobs",
    "candidates",
    "evidence_spans",
    "match_reports",
    "hr_decisions",
    "question_sets",
    "questions",
    "interviews",
    "interview_messages",
    "interview_reports",
    "decision_feedback",
    "step_runs",
    "config_items",
    "config_snapshots",
    "outbox",
    "question_stats",
)

# 兼容旧 API：table_counts() 仍统计原有 5 表
LEGACY_TABLES: tuple[str, ...] = (
    "screening_runs",
    "match_reports",
    "hr_decisions",
    "question_sets",
    "outbox",
)

BUSINESS_SCHEMA = """
CREATE TABLE IF NOT EXISTS screening_runs (
    application_id TEXT NOT NULL,
    run_version INTEGER NOT NULL CHECK (run_version >= 1),
    job_id TEXT NOT NULL DEFAULT '',
    resume_doc_id TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN (
        'pending','awaiting_hr','rejected_hard_gate','needs_manual_education',
        'rejected_by_hr','unqualified','completed','error'
    )),
    parent_run_id TEXT NOT NULL DEFAULT '',
    active_run_version INTEGER NOT NULL DEFAULT 1 CHECK (active_run_version >= 1),
    rerun_count INTEGER NOT NULL DEFAULT 0 CHECK (rerun_count >= 0),
    question_round INTEGER NOT NULL DEFAULT 0 CHECK (question_round >= 0),
    current_question_set_id TEXT NOT NULL DEFAULT '',
    total REAL,
    decision_suggestion TEXT NOT NULL DEFAULT '',
    final_payload_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(final_payload_json)),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (application_id, run_version)
);
CREATE TABLE IF NOT EXISTS match_reports (
    application_id TEXT NOT NULL,
    run_version INTEGER NOT NULL CHECK (run_version >= 1),
    rerun_count INTEGER NOT NULL CHECK (rerun_count >= 0),
    report_json TEXT NOT NULL CHECK (json_valid(report_json)),
    total REAL,
    score_status TEXT NOT NULL CHECK (score_status IN ('scored','insufficient_evidence')),
    created_at TEXT NOT NULL,
    PRIMARY KEY (application_id, run_version, rerun_count)
);
CREATE TABLE IF NOT EXISTS hr_decisions (
    decision_id TEXT PRIMARY KEY,
    application_id TEXT NOT NULL,
    run_version INTEGER NOT NULL CHECK (run_version >= 1),
    rerun_count INTEGER NOT NULL CHECK (rerun_count >= 0),
    parent_run_id TEXT NOT NULL DEFAULT '',
    decision TEXT NOT NULL CHECK (decision IN ('通过','待定','驳回','淘汰')),
    reason TEXT NOT NULL CHECK (length(trim(reason)) > 0),
    rerun_from TEXT CHECK (rerun_from IS NULL OR rerun_from IN ('match_draft','extract_profile')),
    operator TEXT NOT NULL DEFAULT 'hr',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS question_sets (
    id TEXT NOT NULL,
    application_id TEXT NOT NULL,
    run_version INTEGER NOT NULL CHECK (run_version >= 1),
    version INTEGER NOT NULL CHECK (version >= 1),
    status TEXT NOT NULL CHECK (status IN ('draft','locked','unqualified')),
    hash TEXT NOT NULL,
    question_set_json TEXT NOT NULL CHECK (json_valid(question_set_json)),
    created_at TEXT NOT NULL,
    locked_at TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (id, application_id, run_version)
);
CREATE TABLE IF NOT EXISTS outbox (
    event_id TEXT PRIMARY KEY,
    application_id TEXT NOT NULL,
    run_version INTEGER NOT NULL CHECK (run_version >= 1),
    event_type TEXT NOT NULL,
    payload_json TEXT NOT NULL CHECK (json_valid(payload_json)),
    created_at TEXT NOT NULL,
    delivered INTEGER NOT NULL DEFAULT 0 CHECK (delivered IN (0,1))
);

-- ---------------------------------------------------------------------------
-- 冻结数据模型业务表（P0-G1-4）
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS jobs (
    job_id TEXT PRIMARY KEY,
    title TEXT NOT NULL CHECK (length(trim(title)) > 0),
    seniority TEXT NOT NULL DEFAULT 'mid',
    domain TEXT NOT NULL DEFAULT '',
    job_family TEXT NOT NULL DEFAULT '',
    must_have_json TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(must_have_json)),
    nice_to_have_json TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(nice_to_have_json)),
    responsibilities_json TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(responsibilities_json)),
    soft_skills_json TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(soft_skills_json)),
    disqualifiers_json TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(disqualifiers_json)),
    years_required REAL NOT NULL DEFAULT 3 CHECK (years_required >= 0),
    min_degree TEXT NOT NULL DEFAULT 'bachelor' CHECK (min_degree IN (
        'high_school','associate','bachelor','master','doctorate'
    )),
    spec_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(spec_json)),
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('draft','active','archived')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS candidates (
    candidate_id TEXT PRIMARY KEY,
    name TEXT NOT NULL DEFAULT '',
    contact_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(contact_json)),
    degree_level TEXT NOT NULL DEFAULT 'unknown' CHECK (degree_level IN (
        'unknown','high_school','associate','bachelor','master','doctorate'
    )),
    years_of_experience REAL CHECK (years_of_experience IS NULL OR years_of_experience >= 0),
    profile_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(profile_json)),
    pii_redacted INTEGER NOT NULL DEFAULT 1 CHECK (pii_redacted IN (0,1)),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS documents (
    doc_id TEXT PRIMARY KEY,
    kind TEXT NOT NULL CHECK (kind IN ('jd','resume')),
    source_channel TEXT NOT NULL DEFAULT 'upload' CHECK (source_channel IN (
        'upload','feishu','api','seed','manual'
    )),
    source_id TEXT NOT NULL DEFAULT '',
    filename TEXT NOT NULL DEFAULT '',
    sha256 TEXT NOT NULL CHECK (length(sha256) = 64),
    minio_key TEXT NOT NULL DEFAULT '',
    parser TEXT NOT NULL DEFAULT '',
    parse_status TEXT NOT NULL DEFAULT 'received' CHECK (parse_status IN (
        'received','parsed','needs_ocr','needs_password','failed'
    )),
    page_count INTEGER NOT NULL DEFAULT 0 CHECK (page_count >= 0),
    injection_hits_json TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(injection_hits_json)),
    markdown_ref TEXT NOT NULL DEFAULT '',
    job_id TEXT REFERENCES jobs(job_id) ON DELETE SET NULL,
    candidate_id TEXT REFERENCES candidates(candidate_id) ON DELETE SET NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS evidence_spans (
    evidence_id TEXT PRIMARY KEY,
    doc_id TEXT NOT NULL REFERENCES documents(doc_id) ON DELETE CASCADE,
    field TEXT NOT NULL,
    quote TEXT NOT NULL CHECK (length(trim(quote)) > 0),
    char_start INTEGER NOT NULL CHECK (char_start >= 0),
    char_end INTEGER NOT NULL,
    sha256 TEXT NOT NULL CHECK (length(sha256) = 64),
    created_at TEXT NOT NULL,
    CHECK (char_end > char_start),
    UNIQUE (doc_id, field, char_start, char_end)
);
CREATE TABLE IF NOT EXISTS questions (
    question_id TEXT NOT NULL,
    question_set_id TEXT NOT NULL,
    application_id TEXT NOT NULL,
    run_version INTEGER NOT NULL CHECK (run_version >= 1),
    job_id TEXT NOT NULL REFERENCES jobs(job_id),
    question TEXT NOT NULL CHECK (length(trim(question)) > 0),
    category TEXT NOT NULL CHECK (category IN (
        '技术深挖','项目经历','场景设计','行为面','动机与稳定性'
    )),
    difficulty TEXT NOT NULL CHECK (difficulty IN ('基础','进阶','挑战')),
    status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft','published','retired')),
    question_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(question_json)),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (question_set_id, application_id, run_version, question_id),
    FOREIGN KEY (question_set_id, application_id, run_version)
        REFERENCES question_sets(id, application_id, run_version) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS interviews (
    interview_id TEXT PRIMARY KEY,
    application_id TEXT NOT NULL,
    run_version INTEGER NOT NULL DEFAULT 1 CHECK (run_version >= 1),
    parent_run_id TEXT NOT NULL DEFAULT '',
    question_set_id TEXT NOT NULL DEFAULT '',
    persona_id TEXT NOT NULL CHECK (persona_id IN (
        'strict_tech_director','friendly_hr','structured_hiring_manager'
    )),
    persona_version TEXT NOT NULL,
    prompt_hash TEXT NOT NULL,
    persona_locked INTEGER NOT NULL DEFAULT 1 CHECK (persona_locked IN (0,1)),
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN (
        'pending','in_progress','awaiting_hr','completed','aborted'
    )),
    phase TEXT NOT NULL DEFAULT '开场' CHECK (phase IN (
        '开场','简历核实','技术深挖','场景/行为','反问/收尾'
    )),
    state_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(state_json)),
    turn_count INTEGER NOT NULL DEFAULT 0 CHECK (turn_count >= 0),
    started_at TEXT NOT NULL,
    ended_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    CHECK (ended_at IS NULL OR ended_at >= started_at)
);
CREATE TABLE IF NOT EXISTS interview_messages (
    id TEXT PRIMARY KEY,
    interview_id TEXT NOT NULL REFERENCES interviews(interview_id) ON DELETE CASCADE,
    turn_no INTEGER NOT NULL CHECK (turn_no >= 1),
    role TEXT NOT NULL CHECK (role IN ('interviewer','candidate','system','hr')),
    content TEXT NOT NULL,
    analysis_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(analysis_json)),
    plan_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(plan_json)),
    created_at TEXT NOT NULL,
    UNIQUE (interview_id, turn_no, role)
);
CREATE TABLE IF NOT EXISTS interview_reports (
    interview_id TEXT PRIMARY KEY REFERENCES interviews(interview_id) ON DELETE CASCADE,
    final_report_json TEXT NOT NULL CHECK (json_valid(final_report_json)),
    recommendation TEXT NOT NULL CHECK (recommendation IN ('强烈推荐','推荐','待定','不推荐')),
    average_score REAL NOT NULL CHECK (average_score >= 0 AND average_score <= 10),
    hr_decision TEXT CHECK (hr_decision IS NULL OR hr_decision IN ('通过','待定','淘汰')),
    hr_reason TEXT CHECK (hr_reason IS NULL OR length(trim(hr_reason)) > 0),
    hr_operator TEXT NOT NULL DEFAULT 'hr',
    hr_decided_at TEXT,
    persona_snapshot_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(persona_snapshot_json)),
    config_snapshot_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(config_snapshot_json)),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    CHECK (
        hr_decision IS NULL OR hr_decision <> '淘汰'
        OR (hr_reason IS NOT NULL AND length(trim(hr_reason)) > 0)
    )
);
CREATE TABLE IF NOT EXISTS decision_feedback (
    feedback_id TEXT PRIMARY KEY,
    decision_id TEXT NOT NULL,
    application_id TEXT NOT NULL,
    run_version INTEGER NOT NULL DEFAULT 1 CHECK (run_version >= 1),
    decision TEXT NOT NULL CHECK (decision IN ('通过','待定','驳回','淘汰')),
    reason_code TEXT NOT NULL DEFAULT '',
    reason_text TEXT NOT NULL DEFAULT '',
    operator TEXT NOT NULL DEFAULT 'hr',
    prompt_version TEXT NOT NULL DEFAULT '',
    config_snapshot_hash TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS step_runs (
    step_run_id TEXT PRIMARY KEY,
    application_id TEXT NOT NULL DEFAULT '',
    run_version INTEGER NOT NULL DEFAULT 1 CHECK (run_version >= 1),
    interview_id TEXT NOT NULL DEFAULT '',
    thread_id TEXT NOT NULL DEFAULT '',
    node TEXT NOT NULL CHECK (length(trim(node)) > 0),
    skill TEXT NOT NULL DEFAULT '',
    input_hash TEXT NOT NULL DEFAULT '',
    output_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(output_json)),
    error TEXT NOT NULL DEFAULT '',
    latency_ms REAL NOT NULL DEFAULT 0 CHECK (latency_ms >= 0),
    tokens INTEGER NOT NULL DEFAULT 0 CHECK (tokens >= 0),
    cost REAL NOT NULL DEFAULT 0 CHECK (cost >= 0),
    trace_id TEXT NOT NULL,
    prompt_version TEXT NOT NULL DEFAULT '',
    prompt_hash TEXT NOT NULL DEFAULT '',
    mode TEXT NOT NULL DEFAULT 'mock' CHECK (mode IN ('mock','real')),
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS config_items (
    kind TEXT NOT NULL CHECK (kind IN (
        'rubric','questions','interview','settings','core','persona','prompt','skill'
    )),
    logical_key TEXT NOT NULL CHECK (
        length(trim(logical_key)) > 0
        AND instr(logical_key, '..') = 0
        AND instr(logical_key, '/') = 0
        AND instr(logical_key, char(92)) = 0
    ),
    version INTEGER NOT NULL CHECK (version >= 1),
    value_json TEXT NOT NULL CHECK (json_valid(value_json)),
    sha256 TEXT NOT NULL CHECK (length(sha256) = 64),
    schema_version INTEGER NOT NULL DEFAULT 1 CHECK (schema_version >= 1),
    is_current INTEGER NOT NULL DEFAULT 0 CHECK (is_current IN (0,1)),
    updated_at TEXT NOT NULL,
    PRIMARY KEY (kind, logical_key, version)
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_config_items_current
    ON config_items(kind, logical_key) WHERE is_current = 1;
CREATE TABLE IF NOT EXISTS config_snapshots (
    snapshot_id TEXT PRIMARY KEY,
    scope TEXT NOT NULL CHECK (scope IN ('match','interview','eval')),
    ref_id TEXT NOT NULL,
    versions_json TEXT NOT NULL CHECK (json_valid(versions_json)),
    bundle_hash TEXT NOT NULL CHECK (length(bundle_hash) = 64),
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS question_stats (
    question_id TEXT PRIMARY KEY,
    used_count INTEGER NOT NULL DEFAULT 0 CHECK (used_count >= 0),
    hr_adopted_count INTEGER NOT NULL DEFAULT 0 CHECK (hr_adopted_count >= 0),
    hr_modified_count INTEGER NOT NULL DEFAULT 0 CHECK (hr_modified_count >= 0),
    hr_rejected_count INTEGER NOT NULL DEFAULT 0 CHECK (hr_rejected_count >= 0),
    avg_score REAL CHECK (avg_score IS NULL OR (avg_score >= 0 AND avg_score <= 10)),
    discrimination_proxy REAL CHECK (
        discrimination_proxy IS NULL OR (discrimination_proxy >= 0 AND discrimination_proxy <= 1)
    ),
    quality_score REAL CHECK (
        quality_score IS NULL OR (quality_score >= 0 AND quality_score <= 1)
    ),
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_documents_kind ON documents(kind);
CREATE INDEX IF NOT EXISTS idx_evidence_spans_doc ON evidence_spans(doc_id);
CREATE INDEX IF NOT EXISTS idx_questions_set ON questions(question_set_id, application_id, run_version);
CREATE INDEX IF NOT EXISTS idx_interview_messages_interview ON interview_messages(interview_id, turn_no);
CREATE INDEX IF NOT EXISTS idx_step_runs_thread ON step_runs(thread_id);
CREATE INDEX IF NOT EXISTS idx_config_snapshots_ref ON config_snapshots(scope, ref_id);
CREATE INDEX IF NOT EXISTS idx_decision_feedback_decision ON decision_feedback(decision_id);

CREATE TRIGGER IF NOT EXISTS trg_config_snapshots_no_update
BEFORE UPDATE ON config_snapshots
BEGIN
    SELECT RAISE(ABORT, 'config_snapshots is append-only');
END;
CREATE TRIGGER IF NOT EXISTS trg_config_snapshots_no_delete
BEFORE DELETE ON config_snapshots
BEGIN
    SELECT RAISE(ABORT, 'config_snapshots is append-only');
END;
"""

_FINAL_QS_STATUSES = {QuestionSetStatus.LOCKED.value, QuestionSetStatus.UNQUALIFIED.value}


class QuestionSetImmutableError(RuntimeError):
    """题单已锁版/已判 unqualified，禁止覆盖或回退。"""


class RunVersionConflictError(RuntimeError):
    """并发驳回无法安全创建新版本（版本号被其它运行占用且 parent 不匹配）。"""

    code = "RUN_VERSION_CONFLICT"


@dataclass
class OutboxEvent:
    event_id: str
    application_id: str
    run_version: int
    event_type: str
    payload: dict[str, Any]
    created_at: str
    delivered: bool = False


async def connect_sqlite(db_path: str | Path, busy_timeout_ms: int = 5000) -> aiosqlite.Connection:
    """打开 SQLite 连接并启用 WAL + busy_timeout + foreign_keys=ON。"""
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = await aiosqlite.connect(str(path))
    await conn.execute("PRAGMA journal_mode=WAL")
    await conn.execute(f"PRAGMA busy_timeout={int(busy_timeout_ms)}")
    await conn.execute("PRAGMA foreign_keys=ON")
    await conn.commit()
    return conn


def connect_sqlite_sync(
    db_path: str | Path,
    busy_timeout_ms: int = 5000,
    *,
    foreign_keys: bool = True,
) -> sqlite3.Connection:
    """同步连接（供配置缓存 / 脚本使用）：WAL + busy_timeout + foreign_keys=ON。"""
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=max(int(busy_timeout_ms), 0) / 1000.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute(f"PRAGMA busy_timeout={int(busy_timeout_ms)}")
    conn.execute(f"PRAGMA foreign_keys={'ON' if foreign_keys else 'OFF'}")
    conn.commit()
    return conn


def _ensure_columns_sync(conn: sqlite3.Connection) -> None:
    """为旧库幂等补齐新增列（ALTER TABLE ADD COLUMN；不破坏已有数据）。"""
    additions = {
        "screening_runs": [
            ("parent_run_id", "TEXT NOT NULL DEFAULT ''"),
            ("active_run_version", "INTEGER NOT NULL DEFAULT 1"),
        ],
        "hr_decisions": [
            ("parent_run_id", "TEXT NOT NULL DEFAULT ''"),
        ],
        "step_runs": [
            ("prompt_hash", "TEXT NOT NULL DEFAULT ''"),
        ],
    }
    for table, cols in additions.items():
        rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
        existing = {r[1] for r in rows}
        for name, ddl in cols:
            if name not in existing:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")
    conn.execute(
        "UPDATE screening_runs SET active_run_version = run_version "
        "WHERE active_run_version = 1 AND run_version > 1"
    )
    conn.commit()


async def _ensure_columns_async(conn: aiosqlite.Connection) -> None:
    additions = {
        "screening_runs": [
            ("parent_run_id", "TEXT NOT NULL DEFAULT ''"),
            ("active_run_version", "INTEGER NOT NULL DEFAULT 1"),
        ],
        "hr_decisions": [
            ("parent_run_id", "TEXT NOT NULL DEFAULT ''"),
        ],
        "step_runs": [
            ("prompt_hash", "TEXT NOT NULL DEFAULT ''"),
        ],
    }
    for table, cols in additions.items():
        cur = await conn.execute(f"PRAGMA table_info({table})")
        rows = await cur.fetchall()
        existing = {r[1] for r in rows}
        for name, ddl in cols:
            if name not in existing:
                await conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")
    await conn.execute(
        "UPDATE screening_runs SET active_run_version = run_version "
        "WHERE active_run_version = 1 AND run_version > 1"
    )
    await conn.commit()


def init_business_schema_sync(db_path: str | Path, *, busy_timeout_ms: int = 5000) -> sqlite3.Connection:
    """同步初始化业务库 schema（幂等：全部 IF NOT EXISTS，不破坏已有数据）。"""
    conn = connect_sqlite_sync(db_path, busy_timeout_ms)
    conn.executescript(BUSINESS_SCHEMA)
    _ensure_columns_sync(conn)
    conn.commit()
    return conn


def _decode_job_row(row: dict[str, Any]) -> dict[str, Any]:
    """把 jobs 表行解码为 API/引擎可用的岗位字典（spec_json 为完整 JobSpec，列值为准）。"""
    spec = json.loads(row.get("spec_json") or "{}")
    if not isinstance(spec, dict):
        spec = {}
    job = dict(spec)
    job.update(
        {
            "job_id": row["job_id"],
            "title": row["title"],
            "seniority": row.get("seniority") or "",
            "domain": row.get("domain") or "",
            "job_family": row.get("job_family") or "",
            "must_have": json.loads(row.get("must_have_json") or "[]"),
            "nice_to_have": json.loads(row.get("nice_to_have_json") or "[]"),
            "responsibilities": json.loads(row.get("responsibilities_json") or "[]"),
            "soft_skills": json.loads(row.get("soft_skills_json") or "[]"),
            "disqualifiers": json.loads(row.get("disqualifiers_json") or "[]"),
            "years_required": row.get("years_required"),
            "min_degree": row.get("min_degree") or "bachelor",
            "status": row.get("status") or "active",
            "created_at": row.get("created_at") or "",
            "updated_at": row.get("updated_at") or "",
        }
    )
    return job


def _decode_document_row(row: dict[str, Any]) -> dict[str, Any]:
    row["injection_hits"] = json.loads(row.pop("injection_hits_json", "[]") or "[]")
    return row


def _decode_interview_message_row(row: dict[str, Any]) -> dict[str, Any]:
    """解码面试消息行：额外解析 analysis/plan JSON，保留原始 JSON 列。"""
    try:
        row["analysis"] = json.loads(row.get("analysis_json") or "{}")
    except (TypeError, ValueError):
        row["analysis"] = {}
    try:
        row["plan"] = json.loads(row.get("plan_json") or "{}")
    except (TypeError, ValueError):
        row["plan"] = {}
    return row


def _decode_interview_report_row(row: dict[str, Any]) -> dict[str, Any]:
    """解码面试终评报告行：解析 final_report/persona_snapshot/config_snapshot JSON。"""
    for src, dst in (
        ("final_report_json", "final_report"),
        ("persona_snapshot_json", "persona_snapshot"),
        ("config_snapshot_json", "config_snapshot"),
    ):
        try:
            parsed = json.loads(row.get(src) or "{}")
        except (TypeError, ValueError):
            parsed = {}
        row[dst] = parsed if isinstance(parsed, dict) else {}
    return row




def _serialized_write(method):
    """串行化业务库写操作：同一连接上的事务/提交/回滚不得并发交错。

    说明：asyncio.Lock 仅在单进程单事件循环内有效（多进程部署需改为独立连接或
    数据库行锁）；锁内不等待 LLM/网络等长耗时操作，锁序固定为 engine -> store。
    """

    @functools.wraps(method)
    async def wrapper(self, *args, **kwargs):
        async with self._write_lock:
            return await method(self, *args, **kwargs)

    return wrapper

class BusinessStore:
    """业务库访问层（aiosqlite，async）。"""

    def __init__(self, conn: aiosqlite.Connection) -> None:
        self._conn = conn
        self._conn.row_factory = aiosqlite.Row
        # 单进程事件循环内串行化全部写方法（所有 BEGIN IMMEDIATE/commit/rollback 同锁）
        self._write_lock = asyncio.Lock()

    @classmethod
    async def open(cls, db_path: str | Path, *, busy_timeout_ms: int = 5000) -> "BusinessStore":
        conn = await connect_sqlite(db_path, busy_timeout_ms)
        await conn.executescript(BUSINESS_SCHEMA)
        await _ensure_columns_async(conn)
        await conn.commit()
        return cls(conn)

    async def close(self) -> None:
        await self._conn.close()

    # ------------------------------------------------------------------ #
    # screening_runs 筛选运行记录表
    # ------------------------------------------------------------------ #
    @_serialized_write
    async def upsert_run(
        self,
        application_id: str,
        run_version: int,
        *,
        status: str,
        job_id: str | None = None,
        resume_doc_id: str | None = None,
        parent_run_id: str | None = None,
        active_run_version: int | None = None,
        rerun_count: int | None = None,
        question_round: int | None = None,
        current_question_set_id: str | None = None,
        total: float | None = None,
        decision_suggestion: str | None = None,
        final_payload: dict[str, Any] | None = None,
    ) -> None:
        now = utc_now_iso()
        row = await self.get_run(application_id, run_version)
        if row is None:
            await self._conn.execute(
                """INSERT INTO screening_runs
                (application_id, run_version, job_id, resume_doc_id, status, parent_run_id,
                 active_run_version, rerun_count, question_round,
                 current_question_set_id, total, decision_suggestion, final_payload_json, created_at, updated_at)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    application_id, run_version, job_id or "", resume_doc_id or "", status,
                    parent_run_id if parent_run_id is not None else "",
                    int(active_run_version) if active_run_version is not None else int(run_version),
                    int(rerun_count or 0), int(question_round or 0), current_question_set_id or "",
                    total, decision_suggestion or "",
                    json.dumps(final_payload or {}, ensure_ascii=False, sort_keys=True), now, now,
                ),
            )
            await self._conn.commit()
            return
        merged = {
            "status": status,
            "job_id": job_id if job_id is not None else row["job_id"],
            "resume_doc_id": resume_doc_id if resume_doc_id is not None else row["resume_doc_id"],
            "parent_run_id": parent_run_id if parent_run_id is not None else row["parent_run_id"],
            "active_run_version": int(active_run_version)
            if active_run_version is not None
            else int(row["active_run_version"]),
            "rerun_count": int(rerun_count) if rerun_count is not None else int(row["rerun_count"]),
            "question_round": int(question_round) if question_round is not None else int(row["question_round"]),
            "current_question_set_id": current_question_set_id
            if current_question_set_id is not None
            else row["current_question_set_id"],
            "total": total if total is not None else row["total"],
            "decision_suggestion": decision_suggestion
            if decision_suggestion is not None
            else row["decision_suggestion"],
            "final_payload_json": json.dumps(final_payload, ensure_ascii=False, sort_keys=True)
            if final_payload is not None
            else row["final_payload_json"],
        }
        await self._conn.execute(
            """UPDATE screening_runs SET status=?, job_id=?, resume_doc_id=?, parent_run_id=?,
               active_run_version=?, rerun_count=?, question_round=?, current_question_set_id=?,
               total=?, decision_suggestion=?, final_payload_json=?, updated_at=?
               WHERE application_id=? AND run_version=?""",
            (
                merged["status"], merged["job_id"], merged["resume_doc_id"], merged["parent_run_id"],
                merged["active_run_version"], merged["rerun_count"],
                merged["question_round"], merged["current_question_set_id"], merged["total"],
                merged["decision_suggestion"], merged["final_payload_json"], now,
                application_id, run_version,
            ),
        )
        await self._conn.commit()

    async def get_run(self, application_id: str, run_version: int) -> dict[str, Any] | None:
        cur = await self._conn.execute(
            "SELECT * FROM screening_runs WHERE application_id=? AND run_version=?",
            (application_id, run_version),
        )
        row = await cur.fetchone()
        return dict(row) if row is not None else None

    async def list_runs(self) -> list[dict[str, Any]]:
        cur = await self._conn.execute("SELECT * FROM screening_runs ORDER BY application_id, run_version")
        return [dict(r) for r in await cur.fetchall()]

    # ------------------------------------------------------------------ #
    # match_reports 匹配报告表
    # ------------------------------------------------------------------ #
    @_serialized_write
    async def save_match_report(
        self,
        application_id: str,
        run_version: int,
        rerun_count: int,
        report: dict[str, Any],
        *,
        total: float | None,
        score_status: str,
    ) -> None:
        await self._conn.execute(
            """INSERT INTO match_reports
            (application_id, run_version, rerun_count, report_json, total, score_status, created_at)
            VALUES (?,?,?,?,?,?,?)
            ON CONFLICT(application_id, run_version, rerun_count) DO UPDATE SET
              report_json=excluded.report_json, total=excluded.total, score_status=excluded.score_status""",
            (
                application_id, run_version, rerun_count,
                json.dumps(report, ensure_ascii=False, sort_keys=True), total, score_status, utc_now_iso(),
            ),
        )
        await self._conn.commit()

    @_serialized_write
    async def save_evidence_spans(self, spans: list[Any]) -> int:
        """幂等落库证据 span：仅最终报告引用 span 由调用方筛选传入。

        INSERT OR IGNORE 命中 UNIQUE(doc_id, field, char_start, char_end) 或主键时忽略；
        返回实际新增行数（rowcount 累加），不修改既有 evidence_id 格式。
        evidence_spans.doc_id 对 documents 有外键约束：未登记文档（如引擎单测的合成
        doc_id）的 span 跳过落库，避免把合成引用写成孤儿行或让 HR 决策 500。
        """
        inserted = 0
        now = utc_now_iso()
        known_docs: dict[str, bool] = {}
        for span in spans or []:
            if isinstance(span, dict):
                get = span.get
            else:
                get = lambda key, _s=span: getattr(_s, key, None)  # noqa: E731
            evidence_id = str(get("evidence_id") or "")
            doc_id = str(get("doc_id") or "")
            field = str(get("field") or "")
            quote = str(get("quote") or "")
            if not (evidence_id and doc_id and field and quote.strip()):
                continue
            if doc_id not in known_docs:
                cur_doc = await self._conn.execute(
                    "SELECT 1 FROM documents WHERE doc_id=?", (doc_id,)
                )
                known_docs[doc_id] = await cur_doc.fetchone() is not None
            if not known_docs[doc_id]:
                continue
            try:
                char_start = int(get("char_start"))
                char_end = int(get("char_end"))
            except (TypeError, ValueError):
                continue
            if char_start < 0 or char_end <= char_start:
                continue
            sha = str(get("sha256") or "") or hashlib.sha256(quote.encode("utf-8")).hexdigest()
            if len(sha) != 64:
                sha = hashlib.sha256(quote.encode("utf-8")).hexdigest()
            cur = await self._conn.execute(
                """INSERT OR IGNORE INTO evidence_spans
                (evidence_id, doc_id, field, quote, char_start, char_end, sha256, created_at)
                VALUES (?,?,?,?,?,?,?,?)""",
                (evidence_id, doc_id, field, quote, char_start, char_end, sha, now),
            )
            if cur.rowcount and cur.rowcount > 0:
                inserted += cur.rowcount
        await self._conn.commit()
        return inserted

    async def get_match_report(
        self, application_id: str, run_version: int, rerun_count: int | None = None
    ) -> dict[str, Any] | None:
        if rerun_count is None:
            cur = await self._conn.execute(
                "SELECT * FROM match_reports WHERE application_id=? AND run_version=? ORDER BY rerun_count DESC LIMIT 1",
                (application_id, run_version),
            )
        else:
            cur = await self._conn.execute(
                "SELECT * FROM match_reports WHERE application_id=? AND run_version=? AND rerun_count=?",
                (application_id, run_version, rerun_count),
            )
        row = await cur.fetchone()
        if row is None:
            return None
        d = dict(row)
        d["report"] = json.loads(d.pop("report_json"))
        return d

    # ------------------------------------------------------------------ #
    # HR 决策（按 decision_id 幂等）
    # ------------------------------------------------------------------ #
    @_serialized_write
    async def insert_hr_decision(self, record: HRDecisionRecord) -> bool:
        """INSERT OR IGNORE；返回是否新插入。重复 decision_id 不覆盖已有记录（幂等）。"""
        cur = await self._conn.execute(
            """INSERT OR IGNORE INTO hr_decisions
            (decision_id, application_id, run_version, rerun_count, parent_run_id, decision,
             reason, rerun_from, operator, created_at)
            VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (
                record.decision_id, record.application_id, record.run_version, record.rerun_count,
                record.parent_run_id, record.decision.value, record.reason,
                record.rerun_from.value if record.rerun_from is not None else None,
                record.operator, record.created_at,
            ),
        )
        await self._conn.commit()
        return cur.rowcount == 1

    async def list_hr_decisions(self, application_id: str, run_version: int) -> list[dict[str, Any]]:
        cur = await self._conn.execute(
            "SELECT * FROM hr_decisions WHERE application_id=? AND run_version=? ORDER BY rowid",
            (application_id, run_version),
        )
        return [dict(r) for r in await cur.fetchall()]

    @_serialized_write
    async def transition_reject(
        self,
        *,
        record: HRDecisionRecord,
        new_version: int,
        parent_thread_id: str,
        outbox_event_id: str,
        outbox_payload: dict[str, Any],
        final_payload: dict[str, Any] | None = None,
        report: dict[str, Any] | None = None,
        total: float | None = None,
        score_status: str = "",
        job_id: str = "",
        resume_doc_id: str = "",
    ) -> dict[str, Any]:
        """驳回原子事务：旧 run 写审批记录 + 转只读终态 + 建新版本 run + outbox。

        - 旧行不存在时先补建（interrupt 之前零写入，所以驳回时才第一次落旧 run 行）；
        - 以 ``active_run_version`` 做 CAS：``WHERE active_run_version = from_version``；
          只有一个并发者能创建新版本，其余幂等返回已有新版本（或抛冲突异常）；
        - 同 decision_id 重放由 ``INSERT OR IGNORE`` 保证只插一次；
        - 事务内任一步失败整体回滚，不留半新半旧状态。
        """
        app = record.application_id
        from_version = int(record.run_version)
        now = utc_now_iso()
        await self._conn.execute("BEGIN IMMEDIATE")
        try:
            cur = await self._conn.execute(
                "SELECT * FROM screening_runs WHERE application_id=? AND run_version=?",
                (app, from_version),
            )
            old = await cur.fetchone()
            if old is None:
                await self._conn.execute(
                    """INSERT INTO screening_runs
                    (application_id, run_version, job_id, resume_doc_id, status, parent_run_id,
                     active_run_version, rerun_count, question_round, current_question_set_id,
                     total, decision_suggestion, final_payload_json, created_at, updated_at)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        app, from_version, job_id, resume_doc_id, "pending",
                        record.parent_run_id, from_version, int(record.rerun_count), 0, "",
                        None, "", "{}", now, now,
                    ),
                )
            cur2 = await self._conn.execute(
                """UPDATE screening_runs SET status=?, active_run_version=?,
                   final_payload_json=?, updated_at=?
                   WHERE application_id=? AND run_version=? AND active_run_version=?""",
                (
                    "rejected_by_hr", int(new_version),
                    json.dumps(final_payload or {}, ensure_ascii=False), now,
                    app, from_version, from_version,
                ),
            )
            if cur2.rowcount == 1:
                await self._conn.execute(
                    """INSERT OR IGNORE INTO hr_decisions
                    (decision_id, application_id, run_version, rerun_count, parent_run_id,
                     decision, reason, rerun_from, operator, created_at)
                    VALUES (?,?,?,?,?,?,?,?,?,?)""",
                    (
                        record.decision_id, app, from_version, int(record.rerun_count),
                        record.parent_run_id, record.decision.value, record.reason,
                        record.rerun_from.value if record.rerun_from is not None else None,
                        record.operator, record.created_at,
                    ),
                )
                if report is not None:
                    await self._conn.execute(
                        """INSERT INTO match_reports
                        (application_id, run_version, rerun_count, report_json, total, score_status, created_at)
                        VALUES (?,?,?,?,?,?,?)
                        ON CONFLICT(application_id, run_version, rerun_count) DO UPDATE SET
                          report_json=excluded.report_json, total=excluded.total,
                          score_status=excluded.score_status""",
                        (
                            app, from_version, int(record.rerun_count),
                            json.dumps(report, ensure_ascii=False, sort_keys=True),
                            total, score_status, now,
                        ),
                    )
                await self._conn.execute(
                    """INSERT INTO screening_runs
                    (application_id, run_version, job_id, resume_doc_id, status, parent_run_id,
                     active_run_version, rerun_count, question_round, current_question_set_id,
                     total, decision_suggestion, final_payload_json, created_at, updated_at)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        app, int(new_version), job_id, resume_doc_id, "pending",
                        parent_thread_id, int(new_version), 0, 0, "",
                        None, "", "{}", now, now,
                    ),
                )
                await self._conn.execute(
                    """INSERT OR IGNORE INTO outbox
                    (event_id, application_id, run_version, event_type, payload_json, created_at, delivered)
                    VALUES (?,?,?,?,?,?,0)""",
                    (
                        outbox_event_id, app, from_version, "rerun_requested",
                        json.dumps(outbox_payload, ensure_ascii=False, sort_keys=True), now,
                    ),
                )
                await self._conn.execute("COMMIT")
                return {
                    "outcome": "created",
                    "new_version": int(new_version),
                    "new_thread_id": f"screen:{app}:v{int(new_version)}",
                    "inserted_decision": True,
                }
            # CAS 失败：另一个并发者已推进到新版本；校验 parent 指向后幂等返回
            cur3 = await self._conn.execute(
                "SELECT * FROM screening_runs WHERE application_id=? AND run_version=?",
                (app, int(new_version)),
            )
            existing_new = await cur3.fetchone()
            if existing_new is not None and existing_new["parent_run_id"] == parent_thread_id:
                await self._conn.execute("COMMIT")
                return {
                    "outcome": "existing",
                    "new_version": int(new_version),
                    "new_thread_id": f"screen:{app}:v{int(new_version)}",
                    "inserted_decision": False,
                }
            await self._conn.execute("ROLLBACK")
            raise RunVersionConflictError(
                f"并发驳回冲突: application={app} from=v{from_version} new=v{new_version} "
                f"parent_run_id 不匹配或版本已被占用"
            )
        except RunVersionConflictError:
            raise
        except Exception:
            if self._conn.in_transaction:
                await self._conn.execute("ROLLBACK")
            raise

    # ------------------------------------------------------------------ #
    # 题单（草稿可覆盖；locked / unqualified 后不可覆盖/回退）
    # ------------------------------------------------------------------ #
    @_serialized_write
    async def save_question_set(
        self,
        application_id: str,
        run_version: int,
        question_set: dict[str, Any],
    ) -> None:
        qs_id = str(question_set["id"])
        version = int(question_set.get("version", 1))
        status = str(question_set.get("status", "draft"))
        qs_hash = str(question_set.get("hash", ""))
        now = utc_now_iso()

        async def _read_existing():
            cur = await self._conn.execute(
                "SELECT status, hash FROM question_sets WHERE id=? AND application_id=? AND run_version=?",
                (qs_id, application_id, run_version),
            )
            return await cur.fetchone()

        existing = await _read_existing()
        body = json.dumps(question_set, ensure_ascii=False, sort_keys=True)
        if existing is None:
            try:
                await self._conn.execute(
                    """INSERT INTO question_sets
                    (id, application_id, run_version, version, status, hash, question_set_json, created_at, locked_at)
                    VALUES (?,?,?,?,?,?,?,?,?)""",
                    (
                        qs_id, application_id, run_version, version, status, qs_hash, body, now,
                        now if status in _FINAL_QS_STATUSES and status == QuestionSetStatus.LOCKED.value else "",
                    ),
                )
                await self._conn.commit()
                return
            except sqlite3.IntegrityError:
                # 其他连接/进程抢先插入同主键：回滚后重读，按同一套幂等/不可变口径判定
                if self._conn.in_transaction:
                    await self._conn.rollback()
                existing = await _read_existing()
                if existing is None:
                    raise
        if existing["status"] in _FINAL_QS_STATUSES:
            if existing["status"] == status and existing["hash"] == qs_hash:
                return  # 同内容重放：幂等
            raise QuestionSetImmutableError(
                f"题单 {qs_id} 已处于 {existing['status']}，禁止覆盖/回退为 {status}"
            )
        await self._conn.execute(
            """UPDATE question_sets SET version=?, status=?, hash=?, question_set_json=?,
               locked_at=CASE WHEN ?='locked' THEN ? ELSE locked_at END
               WHERE id=? AND application_id=? AND run_version=?""",
            (
                version, status, qs_hash, body,
                status, now if status == QuestionSetStatus.LOCKED.value else "",
                qs_id, application_id, run_version,
            ),
        )
        await self._conn.commit()

    async def get_question_set(
        self, qs_id: str, application_id: str, run_version: int
    ) -> dict[str, Any] | None:
        cur = await self._conn.execute(
            "SELECT * FROM question_sets WHERE id=? AND application_id=? AND run_version=?",
            (qs_id, application_id, run_version),
        )
        row = await cur.fetchone()
        if row is None:
            return None
        d = dict(row)
        d["question_set"] = json.loads(d.pop("question_set_json"))
        return d

    # ------------------------------------------------------------------ #
    # outbox（按 event_id 幂等）
    # ------------------------------------------------------------------ #
    @_serialized_write
    async def insert_outbox(
        self,
        *,
        event_id: str,
        application_id: str,
        run_version: int,
        event_type: str,
        payload: dict[str, Any],
    ) -> bool:
        """INSERT OR IGNORE；返回是否新插入（重复事件不产生第二条通知）。"""
        cur = await self._conn.execute(
            """INSERT OR IGNORE INTO outbox
            (event_id, application_id, run_version, event_type, payload_json, created_at, delivered)
            VALUES (?,?,?,?,?,?,0)""",
            (
                event_id, application_id, run_version, event_type,
                json.dumps(payload, ensure_ascii=False, sort_keys=True), utc_now_iso(),
            ),
        )
        await self._conn.commit()
        return cur.rowcount == 1

    async def list_outbox(self, *, only_pending: bool = False) -> list[dict[str, Any]]:
        sql = "SELECT * FROM outbox"
        if only_pending:
            sql += " WHERE delivered=0"
        sql += " ORDER BY rowid"
        cur = await self._conn.execute(sql)
        out: list[dict[str, Any]] = []
        for r in await cur.fetchall():
            d = dict(r)
            d["payload"] = json.loads(d.pop("payload_json"))
            out.append(d)
        return out

    @_serialized_write
    async def dispatch_outbox(self, notifier: Callable[[dict[str, Any]], None]) -> list[str]:
        """投递未发送事件并标记 delivered=1；返回本次投递的 event_id 列表（重复调用不会重复投递）。"""
        pending = await self.list_outbox(only_pending=True)
        sent: list[str] = []
        for ev in pending:
            notifier(ev)
            await self._conn.execute("UPDATE outbox SET delivered=1 WHERE event_id=?", (ev["event_id"],))
            await self._conn.commit()
            sent.append(ev["event_id"])
        return sent

    # ------------------------------------------------------------------ #
    # jobs（JD 岗位 CRUD，M1 FastAPI 接入层使用）
    # ------------------------------------------------------------------ #
    @_serialized_write
    async def upsert_job(self, job: dict[str, Any], *, status: str = "active") -> dict[str, Any]:
        """写入/更新岗位（按 job_id 幂等 upsert）；返回落库后的岗位视图。"""
        job_id = str(job.get("job_id") or "").strip()
        if not job_id:
            raise ValueError("job_id 必填")
        now = utc_now_iso()
        values = (
            job_id,
            str(job.get("title") or ""),
            str(job.get("seniority") or "mid"),
            str(job.get("domain") or ""),
            str(job.get("job_family") or ""),
            json.dumps(list(job.get("must_have") or []), ensure_ascii=False),
            json.dumps(list(job.get("nice_to_have") or []), ensure_ascii=False),
            json.dumps(list(job.get("responsibilities") or []), ensure_ascii=False),
            json.dumps(list(job.get("soft_skills") or []), ensure_ascii=False),
            json.dumps(list(job.get("disqualifiers") or []), ensure_ascii=False),
            float(job.get("years_required") if job.get("years_required") is not None else 0.0),
            str(job.get("min_degree") or "bachelor"),
            json.dumps(job, ensure_ascii=False, sort_keys=True),
            status,
            now,
            now,
        )
        await self._conn.execute(
            """INSERT INTO jobs
            (job_id, title, seniority, domain, job_family, must_have_json, nice_to_have_json,
             responsibilities_json, soft_skills_json, disqualifiers_json, years_required,
             min_degree, spec_json, status, created_at, updated_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(job_id) DO UPDATE SET
              title=excluded.title, seniority=excluded.seniority, domain=excluded.domain,
              job_family=excluded.job_family, must_have_json=excluded.must_have_json,
              nice_to_have_json=excluded.nice_to_have_json,
              responsibilities_json=excluded.responsibilities_json,
              soft_skills_json=excluded.soft_skills_json,
              disqualifiers_json=excluded.disqualifiers_json,
              years_required=excluded.years_required, min_degree=excluded.min_degree,
              spec_json=excluded.spec_json, status=excluded.status, updated_at=excluded.updated_at""",
            values,
        )
        await self._conn.commit()
        row = await self.get_job(job_id)
        if row is None:  # pragma: no cover - 刚写入必然可读
            raise RuntimeError(f"岗位 {job_id} 写入后读取失败")
        return row

    async def get_job(self, job_id: str) -> dict[str, Any] | None:
        cur = await self._conn.execute("SELECT * FROM jobs WHERE job_id=?", (job_id,))
        row = await cur.fetchone()
        return _decode_job_row(dict(row)) if row is not None else None

    async def list_jobs(self, *, include_archived: bool = False) -> list[dict[str, Any]]:
        if include_archived:
            cur = await self._conn.execute("SELECT * FROM jobs ORDER BY created_at, job_id")
        else:
            cur = await self._conn.execute(
                "SELECT * FROM jobs WHERE status <> 'archived' ORDER BY created_at, job_id"
            )
        return [_decode_job_row(dict(r)) for r in await cur.fetchall()]

    @_serialized_write
    async def set_job_status(self, job_id: str, status: str) -> bool:
        cur = await self._conn.execute(
            "UPDATE jobs SET status=?, updated_at=? WHERE job_id=?", (status, utc_now_iso(), job_id)
        )
        await self._conn.commit()
        return cur.rowcount == 1

    @_serialized_write
    async def delete_job(self, job_id: str) -> bool:
        """物理删除；被引用时由外键/业务层拒绝（调用方先做引用检查或归档）。"""
        cur = await self._conn.execute("DELETE FROM jobs WHERE job_id=?", (job_id,))
        await self._conn.commit()
        return cur.rowcount == 1

    # ------------------------------------------------------------------ #
    # documents（上传文档登记；sha256 幂等查询）
    # ------------------------------------------------------------------ #
    @_serialized_write
    async def save_document(self, doc: dict[str, Any]) -> dict[str, Any]:
        now = utc_now_iso()
        await self._conn.execute(
            """INSERT INTO documents
            (doc_id, kind, source_channel, source_id, filename, sha256, minio_key, parser,
             parse_status, page_count, injection_hits_json, markdown_ref, job_id, candidate_id,
             created_at, updated_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(doc_id) DO UPDATE SET
              source_channel=excluded.source_channel, source_id=excluded.source_id,
              filename=excluded.filename, minio_key=excluded.minio_key, parser=excluded.parser,
              parse_status=excluded.parse_status, page_count=excluded.page_count,
              injection_hits_json=excluded.injection_hits_json, markdown_ref=excluded.markdown_ref,
              job_id=excluded.job_id, candidate_id=excluded.candidate_id,
              updated_at=excluded.updated_at""",
            (
                str(doc["doc_id"]),
                str(doc.get("kind") or "resume"),
                str(doc.get("source_channel") or "upload"),
                str(doc.get("source_id") or ""),
                str(doc.get("filename") or ""),
                str(doc["sha256"]),
                str(doc.get("minio_key") or ""),
                str(doc.get("parser") or ""),
                str(doc.get("parse_status") or "received"),
                int(doc.get("page_count") or 0),
                json.dumps(list(doc.get("injection_hits") or []), ensure_ascii=False),
                str(doc.get("markdown_ref") or ""),
                doc.get("job_id"),
                doc.get("candidate_id"),
                now,
                now,
            ),
        )
        await self._conn.commit()
        row = await self.get_document(str(doc["doc_id"]))
        if row is None:  # pragma: no cover
            raise RuntimeError(f"文档 {doc['doc_id']} 写入后读取失败")
        return row

    async def get_document(self, doc_id: str) -> dict[str, Any] | None:
        cur = await self._conn.execute("SELECT * FROM documents WHERE doc_id=?", (doc_id,))
        row = await cur.fetchone()
        return _decode_document_row(dict(row)) if row is not None else None

    async def find_document_by_sha256(self, sha256: str, *, kind: str = "resume") -> dict[str, Any] | None:
        cur = await self._conn.execute(
            "SELECT * FROM documents WHERE sha256=? AND kind=? ORDER BY created_at, doc_id LIMIT 1",
            (sha256, kind),
        )
        row = await cur.fetchone()
        return _decode_document_row(dict(row)) if row is not None else None

    async def list_documents(self, *, kind: str | None = None) -> list[dict[str, Any]]:
        if kind is None:
            cur = await self._conn.execute("SELECT * FROM documents ORDER BY created_at, doc_id")
        else:
            cur = await self._conn.execute(
                "SELECT * FROM documents WHERE kind=? ORDER BY created_at, doc_id", (kind,)
            )
        return [_decode_document_row(dict(r)) for r in await cur.fetchall()]

    # ------------------------------------------------------------------ #
    # question_sets 查询（按申请/版本；导出与 API 查询用）
    # ------------------------------------------------------------------ #
    async def list_question_sets(
        self, application_id: str, *, run_version: int | None = None
    ) -> list[dict[str, Any]]:
        if run_version is None:
            cur = await self._conn.execute(
                "SELECT * FROM question_sets WHERE application_id=? ORDER BY run_version DESC, created_at DESC",
                (application_id,),
            )
        else:
            cur = await self._conn.execute(
                "SELECT * FROM question_sets WHERE application_id=? AND run_version=? ORDER BY created_at DESC",
                (application_id, int(run_version)),
            )
        out: list[dict[str, Any]] = []
        for r in await cur.fetchall():
            d = dict(r)
            d["question_set"] = json.loads(d.pop("question_set_json"))
            out.append(d)
        return out

    # ------------------------------------------------------------------ #
    # 场景二：模拟面试（interviews / interview_messages / interview_reports /
    # decision_feedback）——全部按业务主键幂等 upsert，供 resume/重放安全使用
    # ------------------------------------------------------------------ #
    @_serialized_write
    async def save_interview(self, record: dict[str, Any]) -> dict[str, Any]:
        """创建或更新面试会话行（interviews 主键 interview_id；不覆盖 started_at/created_at）。"""
        now = utc_now_iso()
        interview_id = str(record.get("interview_id") or "").strip()
        if not interview_id:
            raise ValueError("interview_id 不能为空")
        state_json = record.get("state_json")
        if not isinstance(state_json, str):
            state_json = json.dumps(record.get("state") or {}, ensure_ascii=False)
        await self._conn.execute(
            """
            INSERT INTO interviews (
                interview_id, application_id, run_version, parent_run_id, question_set_id,
                persona_id, persona_version, prompt_hash, persona_locked, status, phase,
                state_json, turn_count, started_at, ended_at, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(interview_id) DO UPDATE SET
                application_id = excluded.application_id,
                run_version = excluded.run_version,
                parent_run_id = excluded.parent_run_id,
                question_set_id = excluded.question_set_id,
                persona_id = excluded.persona_id,
                persona_version = excluded.persona_version,
                prompt_hash = excluded.prompt_hash,
                persona_locked = excluded.persona_locked,
                status = excluded.status,
                phase = excluded.phase,
                state_json = excluded.state_json,
                turn_count = excluded.turn_count,
                ended_at = excluded.ended_at,
                updated_at = excluded.updated_at
            """,
            (
                interview_id,
                str(record.get("application_id") or ""),
                int(record.get("run_version") or 1),
                str(record.get("parent_run_id") or ""),
                str(record.get("question_set_id") or ""),
                str(record.get("persona_id") or ""),
                str(record.get("persona_version") or ""),
                str(record.get("prompt_hash") or ""),
                int(record.get("persona_locked", 1)),
                str(record.get("status") or "pending"),
                str(record.get("phase") or "开场"),
                state_json,
                int(record.get("turn_count") or 0),
                str(record.get("started_at") or now),
                record.get("ended_at"),
                str(record.get("created_at") or now),
                str(record.get("updated_at") or now),
            ),
        )
        await self._conn.commit()

    async def get_interview(self, interview_id: str) -> dict[str, Any] | None:
        """按 interview_id 读取面试会话（state_json 额外解析为 state 字典）。"""
        cur = await self._conn.execute("SELECT * FROM interviews WHERE interview_id=?", (str(interview_id),))
        row = await cur.fetchone()
        if row is None:
            return None
        data = dict(row)
        try:
            data["state"] = json.loads(data.get("state_json") or "{}")
        except (TypeError, ValueError):
            data["state"] = {}
        return data

    async def list_interviews(self, application_id: str | None = None) -> list[dict[str, Any]]:
        """列出面试会话（可按 application_id 过滤），按创建时间倒序。"""
        if application_id is None:
            cur = await self._conn.execute(
                "SELECT interview_id FROM interviews ORDER BY created_at DESC, interview_id DESC"
            )
        else:
            cur = await self._conn.execute(
                "SELECT interview_id FROM interviews WHERE application_id=? ORDER BY created_at DESC, interview_id DESC",
                (str(application_id),),
            )
        out: list[dict[str, Any]] = []
        for row in await cur.fetchall():
            item = await self.get_interview(str(row["interview_id"]))
            if item is not None:
                out.append(item)
        return out

    @_serialized_write
    async def save_interview_message(self, message: dict[str, Any]) -> dict[str, Any]:
        """幂等写入单条面试消息：唯一键 (interview_id, turn_no, role)。"""
        interview_id = str(message.get("interview_id") or "").strip()
        role = str(message.get("role") or "").strip()
        turn_no = int(message.get("turn_no") or 0)
        if not interview_id or turn_no < 1 or role not in ("interviewer", "candidate", "system", "hr"):
            raise ValueError("面试消息字段非法")
        msg_id = str(message.get("id") or f"imsg:{interview_id}:{turn_no}:{role}")
        analysis_json = message.get("analysis_json")
        if not isinstance(analysis_json, str):
            analysis_json = json.dumps(message.get("analysis") or {}, ensure_ascii=False)
        plan_json = message.get("plan_json")
        if not isinstance(plan_json, str):
            plan_json = json.dumps(message.get("plan") or {}, ensure_ascii=False)
        now = str(message.get("created_at") or utc_now_iso())
        await self._conn.execute(
            """
            INSERT INTO interview_messages (
                id, interview_id, turn_no, role, content, analysis_json, plan_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(interview_id, turn_no, role) DO UPDATE SET
                content = excluded.content,
                analysis_json = excluded.analysis_json,
                plan_json = excluded.plan_json
            """,
            (
                msg_id,
                interview_id,
                turn_no,
                role,
                str(message.get("content") or ""),
                analysis_json,
                plan_json,
                now,
            ),
        )
        await self._conn.commit()
        cur = await self._conn.execute(
            "SELECT * FROM interview_messages WHERE interview_id=? AND turn_no=? AND role=?",
            (interview_id, turn_no, role),
        )
        row = await cur.fetchone()
        return _decode_interview_message_row(dict(row)) if row is not None else {}

    async def list_interview_messages(
        self, interview_id: str, *, after_turn_no: int | None = None
    ) -> list[dict[str, Any]]:
        """读取某场面试的消息（按轮次升序，可按 after_turn_no 断线重连增量拉取）。"""
        if after_turn_no is None:
            cur = await self._conn.execute(
                "SELECT * FROM interview_messages WHERE interview_id=? ORDER BY turn_no ASC, CASE role WHEN 'system' THEN 0 WHEN 'interviewer' THEN 1 WHEN 'candidate' THEN 2 WHEN 'hr' THEN 3 ELSE 4 END ASC",
                (str(interview_id),),
            )
        else:
            cur = await self._conn.execute(
                "SELECT * FROM interview_messages WHERE interview_id=? AND turn_no>? ORDER BY turn_no ASC, CASE role WHEN 'system' THEN 0 WHEN 'interviewer' THEN 1 WHEN 'candidate' THEN 2 WHEN 'hr' THEN 3 ELSE 4 END ASC",
                (str(interview_id), int(after_turn_no)),
            )
        return [_decode_interview_message_row(dict(r)) for r in await cur.fetchall()]

    @_serialized_write
    async def save_interview_report(
        self,
        interview_id: str,
        report: dict[str, Any],
        *,
        persona_snapshot: dict[str, Any] | None = None,
        config_snapshot: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """幂等写入/刷新终评报告行（不覆盖已有 HR 决策字段；HR 终局通过 update_interview_report_hr 更新）。"""
        now = utc_now_iso()
        recommendation = str(report.get("recommendation") or "待定")
        if recommendation not in ("强烈推荐", "推荐", "待定", "不推荐"):
            raise ValueError(f"非法规格推荐结论: {recommendation!r}")
        avg = report.get("average_score")
        try:
            avg_value = float(avg) if avg is not None else 0.0
        except (TypeError, ValueError):
            avg_value = 0.0
        avg_value = max(0.0, min(10.0, round(avg_value, 2)))
        await self._conn.execute(
            """
            INSERT INTO interview_reports (
                interview_id, final_report_json, recommendation, average_score,
                hr_decision, hr_reason, hr_operator, hr_decided_at,
                persona_snapshot_json, config_snapshot_json, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(interview_id) DO UPDATE SET
                final_report_json = excluded.final_report_json,
                recommendation = excluded.recommendation,
                average_score = excluded.average_score,
                updated_at = excluded.updated_at
            """,
            (
                str(interview_id),
                json.dumps(report, ensure_ascii=False, sort_keys=True),
                recommendation,
                avg_value,
                None,
                None,
                "hr",
                None,
                json.dumps(persona_snapshot or {}, ensure_ascii=False),
                json.dumps(config_snapshot or {}, ensure_ascii=False),
                now,
                now,
            ),
        )
        await self._conn.commit()
        row = await self.get_interview_report(str(interview_id))
        if row is None:  # pragma: no cover
            raise RuntimeError(f"面试报告 {interview_id} 写入后读取失败")
        return row

    @_serialized_write
    async def update_interview_report_hr(
        self,
        interview_id: str,
        decision: str,
        reason: str | None,
        *,
        operator: str = "hr",
        decided_at: str | None = None,
    ) -> dict[str, Any] | None:
        """更新终评报告的 HR 终局字段（淘汰必须非空理由由表级 CHECK 兜底）。"""
        if decision not in ("通过", "待定", "淘汰"):
            raise ValueError(f"非法 HR 决策: {decision!r}")
        clean_reason = (str(reason).strip() if reason is not None else "") or None
        if decision == "淘汰" and clean_reason is None:
            raise ValueError("淘汰必须填写非空理由")
        now = str(decided_at or utc_now_iso())
        await self._conn.execute(
            """
            UPDATE interview_reports
            SET hr_decision=?, hr_reason=?, hr_operator=?, hr_decided_at=?, updated_at=?
            WHERE interview_id=?
            """,
            (decision, clean_reason, str(operator or "hr"), now, now, str(interview_id)),
        )
        await self._conn.commit()
        return await self.get_interview_report(str(interview_id))

    async def get_interview_report(self, interview_id: str) -> dict[str, Any] | None:
        """读取终评报告行（解析 final_report_json/persona_snapshot_json/config_snapshot_json）。"""
        cur = await self._conn.execute(
            "SELECT * FROM interview_reports WHERE interview_id=?", (str(interview_id),)
        )
        row = await cur.fetchone()
        return _decode_interview_report_row(dict(row)) if row is not None else None

    async def list_interview_reports(self, application_id: str | None = None) -> list[dict[str, Any]]:
        """列出终评报告（可按 application_id 关联过滤）。"""
        if application_id is None:
            cur = await self._conn.execute(
                "SELECT interview_id FROM interview_reports ORDER BY created_at DESC, interview_id DESC"
            )
        else:
            cur = await self._conn.execute(
                """
                SELECT r.interview_id AS interview_id FROM interview_reports r
                JOIN interviews i ON i.interview_id = r.interview_id
                WHERE i.application_id = ?
                ORDER BY r.created_at DESC, r.interview_id DESC
                """,
                (str(application_id),),
            )
        out: list[dict[str, Any]] = []
        for row in await cur.fetchall():
            item = await self.get_interview_report(str(row["interview_id"]))
            if item is not None:
                out.append(item)
        return out

    @_serialized_write
    async def record_decision_feedback(self, feedback: dict[str, Any]) -> dict[str, Any]:
        """幂等写入 HR 决策反馈（feedback_id 确定性派生；同一条重放不重复插入）。"""
        feedback_id = str(feedback.get("feedback_id") or "").strip()
        if not feedback_id:
            raise ValueError("feedback_id 不能为空")
        decision = str(feedback.get("decision") or "")
        if decision not in ("通过", "待定", "驳回", "淘汰"):
            raise ValueError(f"非法 feedback decision: {decision!r}")
        now = str(feedback.get("created_at") or utc_now_iso())
        await self._conn.execute(
            """
            INSERT INTO decision_feedback (
                feedback_id, decision_id, application_id, run_version, decision,
                reason_code, reason_text, operator, prompt_version, config_snapshot_hash, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(feedback_id) DO UPDATE SET
                decision = excluded.decision,
                reason_code = excluded.reason_code,
                reason_text = excluded.reason_text,
                operator = excluded.operator,
                prompt_version = excluded.prompt_version,
                config_snapshot_hash = excluded.config_snapshot_hash
            """,
            (
                feedback_id,
                str(feedback.get("decision_id") or ""),
                str(feedback.get("application_id") or ""),
                int(feedback.get("run_version") or 1),
                decision,
                str(feedback.get("reason_code") or ""),
                str(feedback.get("reason_text") or ""),
                str(feedback.get("operator") or "hr"),
                str(feedback.get("prompt_version") or ""),
                str(feedback.get("config_snapshot_hash") or ""),
                now,
            ),
        )
        await self._conn.commit()
        cur = await self._conn.execute("SELECT * FROM decision_feedback WHERE feedback_id=?", (feedback_id,))
        row = await cur.fetchone()
        return dict(row) if row is not None else {}

    async def list_decision_feedback(
        self, *, decision_id: str | None = None, application_id: str | None = None
    ) -> list[dict[str, Any]]:
        """查询 HR 决策反馈（可按 decision_id / application_id 过滤，按创建时间升序）。"""
        clauses: list[str] = []
        params: list[Any] = []
        if decision_id is not None:
            clauses.append("decision_id=?")
            params.append(str(decision_id))
        if application_id is not None:
            clauses.append("application_id=?")
            params.append(str(application_id))
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        cur = await self._conn.execute(
            f"SELECT * FROM decision_feedback{where} ORDER BY created_at ASC, feedback_id ASC",  # noqa: S608
            params,
        )
        return [dict(r) for r in await cur.fetchall()]

    @_serialized_write
    async def record_step_run(self, record: dict[str, Any]) -> None:
        """幂等写入节点级审计行（同一 step_run_id 重放/resume 时覆盖为最新一次执行结果）。"""
        await self._conn.execute(
            """
            INSERT INTO step_runs (
                step_run_id, application_id, run_version, interview_id, thread_id, node, skill,
                input_hash, output_json, error, latency_ms, tokens, cost, trace_id,
                prompt_version, prompt_hash, mode, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(step_run_id) DO UPDATE SET
                application_id = excluded.application_id,
                run_version = excluded.run_version,
                interview_id = excluded.interview_id,
                thread_id = excluded.thread_id,
                node = excluded.node,
                skill = excluded.skill,
                input_hash = excluded.input_hash,
                output_json = excluded.output_json,
                error = excluded.error,
                latency_ms = excluded.latency_ms,
                tokens = excluded.tokens,
                cost = excluded.cost,
                trace_id = excluded.trace_id,
                prompt_version = excluded.prompt_version,
                prompt_hash = excluded.prompt_hash,
                mode = excluded.mode,
                created_at = excluded.created_at
            """,
            (
                str(record["step_run_id"]),
                str(record.get("application_id") or ""),
                int(record.get("run_version") or 1),
                str(record.get("interview_id") or ""),
                str(record.get("thread_id") or ""),
                str(record.get("node") or ""),
                str(record.get("skill") or ""),
                str(record.get("input_hash") or ""),
                str(record.get("output_json") or "{}"),
                str(record.get("error") or ""),
                float(record.get("latency_ms") or 0.0),
                int(record.get("tokens") or 0),
                float(record.get("cost") or 0.0),
                str(record.get("trace_id") or ""),
                str(record.get("prompt_version") or ""),
                str(record.get("prompt_hash") or ""),
                str(record.get("mode") or "mock"),
                str(record.get("created_at") or utc_now_iso()),
            ),
        )
        await self._conn.commit()

    async def list_step_runs(
        self, *, thread_id: str | None = None, application_id: str | None = None
    ) -> list[dict[str, Any]]:
        """查询节点级审计行（按 thread_id / application_id 过滤，按创建时间与节点排序）。"""
        clauses: list[str] = []
        params: list[Any] = []
        if thread_id is not None:
            clauses.append("thread_id=?")
            params.append(thread_id)
        if application_id is not None:
            clauses.append("application_id=?")
            params.append(application_id)
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        cur = await self._conn.execute(
            f"SELECT * FROM step_runs{where} ORDER BY created_at, node",  # noqa: S608 - 固定白名单条件
            params,
        )
        rows = await cur.fetchall()
        return [dict(r) for r in rows]

    async def table_counts(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for table in LEGACY_TABLES:
            cur = await self._conn.execute(f"SELECT COUNT(*) AS c FROM {table}")  # noqa: S608 - 固定表名
            row = await cur.fetchone()
            counts[table] = int(row["c"]) if row is not None else 0
        return counts
