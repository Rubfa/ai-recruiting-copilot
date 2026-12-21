"""G1 业务库 schema 约束与迁移测试（P0-G1-4 / P0-G1-5 / DOM-11 / DOM-13）。"""
from __future__ import annotations

import asyncio
import sqlite3
from pathlib import Path

import pytest

from app.core.db import (
    BUSINESS_SCHEMA,
    BUSINESS_TABLES,
    LEGACY_TABLES,
    BusinessStore,
    connect_sqlite,
    connect_sqlite_sync,
    init_business_schema_sync,
)
from app.domain.models import HRDecisionRecord

pytestmark = [pytest.mark.m0_contract, pytest.mark.unit]

TS = "2026-01-01T00:00:00Z"
FREEZE_LEGACY_DDL = """
CREATE TABLE IF NOT EXISTS screening_runs (
  application_id TEXT NOT NULL, run_version INTEGER NOT NULL, job_id TEXT DEFAULT '',
  status TEXT DEFAULT 'pending', PRIMARY KEY (application_id, run_version));
CREATE TABLE IF NOT EXISTS match_reports (
  application_id TEXT NOT NULL, run_version INTEGER NOT NULL, rerun_count INTEGER NOT NULL,
  report_json TEXT NOT NULL, created_at TEXT NOT NULL,
  PRIMARY KEY (application_id, run_version, rerun_count));
"""


def _conn(db: Path) -> sqlite3.Connection:
    """独立 sqlite3 连接（显式开启 foreign_keys，模拟外部探针）。"""
    conn = sqlite3.connect(str(db))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def _tables(conn: sqlite3.Connection) -> set[str]:
    rows = conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    return {r[0] for r in rows}


def _seed_doc(conn: sqlite3.Connection, doc_id: str = "doc-1") -> None:
    conn.execute(
        "INSERT INTO documents(doc_id, kind, sha256, created_at, updated_at) VALUES (?,?,?,?,?)",
        (doc_id, "resume", "a" * 64, TS, TS),
    )


def _seed_question_set(conn: sqlite3.Connection, qs_id: str = "qs-1", app: str = "app-1") -> None:
    conn.execute(
        "INSERT INTO question_sets(id, application_id, run_version, version, status, hash, "
        "question_set_json, created_at) VALUES (?,?,?,?,?,?,?,?)",
        (qs_id, app, 1, 1, "draft", "b" * 64, "{}", TS),
    )


def _seed_interview(conn: sqlite3.Connection, interview_id: str = "iv-1") -> None:
    conn.execute(
        "INSERT INTO interviews(interview_id, application_id, run_version, persona_id, "
        "persona_version, prompt_hash, started_at, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
        (interview_id, "app-1", 1, "friendly_hr", "0.1.0", "p" * 16, TS, TS, TS),
    )


def _seed_job(conn: sqlite3.Connection, job_id: str = "jd-1", **over: object) -> None:
    vals = {
        "job_id": job_id,
        "title": "AI 工程师",
        "years_required": 3.0,
        "min_degree": "bachelor",
        "created_at": TS,
        "updated_at": TS,
    }
    vals.update(over)
    cols = ", ".join(vals)
    marks = ", ".join("?" for _ in vals)
    conn.execute(f"INSERT INTO jobs({cols}) VALUES ({marks})", tuple(vals.values()))


# --------------------------------------------------------------------------- #
# 初始化 / 表清单 / PRAGMA
# --------------------------------------------------------------------------- #
def test_all_17_tables_present_and_pragmas_effective(tmp_path):
    db = tmp_path / "sub" / "biz.sqlite"
    conn = init_business_schema_sync(db, busy_timeout_ms=5000)
    try:
        names = _tables(conn)
        expected = {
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
            "screening_jobs",
        }
        assert len(BUSINESS_TABLES) == 18
        assert expected == set(BUSINESS_TABLES)
        assert expected <= names
        assert set(LEGACY_TABLES) <= names
        assert "screening_runs" in names

        assert conn.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert conn.execute("PRAGMA busy_timeout").fetchone()[0] == 5000
    finally:
        conn.close()

    # 独立连接读取：WAL 持久化在库文件上
    raw = sqlite3.connect(str(db))
    try:
        assert raw.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
    finally:
        raw.close()


def test_async_connect_sqlite_enables_foreign_keys_and_business_store_compatible(tmp_path):
    db = tmp_path / "biz.sqlite"

    async def run() -> None:
        conn = await connect_sqlite(db, busy_timeout_ms=3000)
        try:
            assert (await (await conn.execute("PRAGMA foreign_keys")).fetchone())[0] == 1
            assert (await (await conn.execute("PRAGMA journal_mode")).fetchone())[0].lower() == "wal"
            assert (await (await conn.execute("PRAGMA busy_timeout")).fetchone())[0] == 3000
        finally:
            await conn.close()

        store = await BusinessStore.open(db)
        try:
            await store.upsert_run("app-1", 1, status="pending", job_id="jd-1", resume_doc_id="doc-1")
            run = await store.get_run("app-1", 1)
            assert run is not None and run["status"] == "pending"
            counts = await store.table_counts()
            # 既有 5 表 API 兼容
            assert set(counts) == {
                "screening_runs",
                "match_reports",
                "hr_decisions",
                "question_sets",
                "outbox",
            }
            # hr_decisions 四值 CHECK 与幂等插入
            rec = HRDecisionRecord(
                decision_id="hr-1",
                application_id="app-1",
                run_version=1,
                rerun_count=0,
                decision="驳回",
                reason="需重跑",
                rerun_from="match_draft",
                operator="hr",
                created_at=TS,
            )
            assert await store.insert_hr_decision(rec) is True
            assert await store.insert_hr_decision(rec) is False  # 幂等
            assert len(await store.list_hr_decisions("app-1", 1)) == 1
        finally:
            await store.close()

    asyncio.run(run())


def test_init_is_idempotent_preserves_existing_data(tmp_path):
    db = tmp_path / "biz.sqlite"
    conn = init_business_schema_sync(db)
    _seed_doc(conn, "doc-keep")
    _seed_job(conn, "jd-keep")
    conn.commit()
    conn.close()

    # 重复初始化：不报错、不破坏数据
    conn2 = init_business_schema_sync(db)
    try:
        assert conn2.execute("SELECT COUNT(*) FROM documents WHERE doc_id='doc-keep'").fetchone()[0] == 1
        assert conn2.execute("SELECT COUNT(*) FROM jobs WHERE job_id='jd-keep'").fetchone()[0] == 1
        assert set(BUSINESS_TABLES) <= _tables(conn2)
    finally:
        conn2.close()


def test_init_upgrades_legacy_schema_without_dropping_data(tmp_path):
    db = tmp_path / "old.sqlite"
    raw = sqlite3.connect(str(db))
    raw.executescript(FREEZE_LEGACY_DDL)
    raw.execute(
        "INSERT INTO screening_runs(application_id, run_version, job_id, status) VALUES (?,?,?,?)",
        ("legacy-app", 1, "jd-old", "awaiting_hr"),
    )
    raw.commit()
    raw.close()

    conn = init_business_schema_sync(db)
    try:
        assert set(BUSINESS_TABLES) <= _tables(conn)
        row = conn.execute(
            "SELECT job_id, status FROM screening_runs WHERE application_id='legacy-app'"
        ).fetchone()
        assert row["job_id"] == "jd-old" and row["status"] == "awaiting_hr"
    finally:
        conn.close()


# --------------------------------------------------------------------------- #
# config_items 部分唯一索引 / PK / CHECK
# --------------------------------------------------------------------------- #
def _insert_config(conn: sqlite3.Connection, kind="settings", key="global", version=1, current=1, sha="a" * 64):
    conn.execute(
        "INSERT INTO config_items(kind, logical_key, version, value_json, sha256, is_current, updated_at) "
        "VALUES (?,?,?,?,?,?,?)",
        (kind, key, version, '{"x":1}', sha, current, TS),
    )


def test_config_items_partial_unique_index_and_negative_cases(tmp_path):
    db = tmp_path / "biz.sqlite"
    conn = init_business_schema_sync(db)
    try:
        idx = conn.execute("PRAGMA index_list(config_items)").fetchall()
        partial_unique = [
            r for r in idx if r["unique"] == 1 and r["partial"] == 1
        ]
        assert any("config_items" in (r["name"] or "") for r in partial_unique)
        sql = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='index' AND name LIKE 'ux_config_items_current%'"
        ).fetchone()["sql"]
        assert sql and sql.lower().startswith("create unique index")
        assert "where is_current = 1" in sql.lower()

        # 第一个 current=1 成功
        _insert_config(conn, current=1, version=1)
        conn.commit()
        # 同一 kind+logical_key 第二个 current=1 必须失败（部分唯一索引）
        with pytest.raises(sqlite3.IntegrityError):
            _insert_config(conn, current=1, version=2)
        conn.rollback()
        # 第二个版本但 is_current=0 合法
        _insert_config(conn, current=0, version=2)
        conn.commit()
        # 不同 logical_key 可以有各自 current=1
        _insert_config(conn, kind="rubric", key="match_11d", version=1, current=1)
        conn.commit()
        # 同一区间的第二个 current=1 也失败
        with pytest.raises(sqlite3.IntegrityError):
            _insert_config(conn, kind="rubric", key="match_11d", version=2, current=1)
        conn.rollback()
        # 重复 PK 失败
        with pytest.raises(sqlite3.IntegrityError):
            _insert_config(conn, current=0, version=1)
        conn.rollback()
        # kind 白名单 CHECK
        with pytest.raises(sqlite3.IntegrityError):
            _insert_config(conn, kind="hr_decisions", key="x", version=1, current=1)
        conn.rollback()
        # logical_key 禁止路径穿越 / 空
        for bad_key in ("../x", "", "a..b", "a/b"):
            with pytest.raises(sqlite3.IntegrityError):
                _insert_config(conn, kind="settings", key=bad_key, version=9, current=0)
            conn.rollback()
        # version 必须 >= 1（CHECK 约束）
        with pytest.raises(sqlite3.IntegrityError):
            _insert_config(conn, kind="settings", key="v0", version=0, current=0)
        conn.rollback()
        # value_json 必须合法 JSON
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO config_items(kind, logical_key, version, value_json, sha256, is_current, updated_at) "
                "VALUES ('settings','badjson',1,'{not json','" + "a" * 64 + "',0,?)",
                (TS,),
            )
        conn.rollback()
        # sha256 长度 CHECK
        with pytest.raises(sqlite3.IntegrityError):
            _insert_config(conn, kind="settings", key="badsha", version=1, current=0, sha="short")
        conn.rollback()
        # is_current 仅 0/1
        with pytest.raises(sqlite3.IntegrityError):
            _insert_config(conn, kind="settings", key="badcur", version=1, current=2)
        conn.rollback()

        assert conn.execute("SELECT COUNT(*) FROM config_items WHERE is_current=1").fetchone()[0] == 2
        assert conn.execute("SELECT COUNT(*) FROM config_items").fetchone()[0] == 3
    finally:
        conn.close()


def test_config_snapshots_append_only_triggers(tmp_path):
    db = tmp_path / "biz.sqlite"
    conn = init_business_schema_sync(db)
    try:
        conn.execute(
            "INSERT INTO config_snapshots(snapshot_id, scope, ref_id, versions_json, bundle_hash, created_at) "
            "VALUES ('snap-1','match','app-1','{}',?,?)",
            ("a" * 64, TS),
        )
        conn.commit()
        with pytest.raises(sqlite3.DatabaseError):
            conn.execute("UPDATE config_snapshots SET ref_id='hacked' WHERE snapshot_id='snap-1'")
        conn.rollback()
        with pytest.raises(sqlite3.DatabaseError):
            conn.execute("DELETE FROM config_snapshots WHERE snapshot_id='snap-1'")
        conn.rollback()
        # scope CHECK / bundle_hash 长度 CHECK
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO config_snapshots(snapshot_id, scope, ref_id, versions_json, bundle_hash, created_at) "
                "VALUES ('snap-2','bad','x','{}',?,?)",
                ("a" * 64, TS),
            )
        conn.rollback()
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO config_snapshots(snapshot_id, scope, ref_id, versions_json, bundle_hash, created_at) "
                "VALUES ('snap-3','match','x','{}','short',?)",
                (TS,),
            )
        conn.rollback()
        assert conn.execute("SELECT ref_id FROM config_snapshots WHERE snapshot_id='snap-1'").fetchone()[0] == "app-1"
    finally:
        conn.close()


# --------------------------------------------------------------------------- #
# 外键 / 级联 / NOT NULL / CHECK
# --------------------------------------------------------------------------- #
def test_foreign_keys_enforced_cascade_and_set_null(tmp_path):
    db = tmp_path / "biz.sqlite"
    conn = init_business_schema_sync(db)
    try:
        # 孤儿 evidence_spans（doc 不存在）失败
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO evidence_spans(evidence_id, doc_id, field, quote, char_start, char_end, sha256, created_at) "
                "VALUES ('ev-1','missing-doc','skills','q',0,1,?,?)",
                ("a" * 64, TS),
            )
        conn.rollback()
        # 孤儿 interview_messages 失败
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO interview_messages(id, interview_id, turn_no, role, content, created_at) "
                "VALUES ('m-1','missing-iv',1,'candidate','hi',?)",
                (TS,),
            )
        conn.rollback()
        # 孤儿 document.job_id 失败
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO documents(doc_id, kind, sha256, job_id, created_at, updated_at) "
                "VALUES ('doc-x','jd',?, 'missing-job', ?, ?)",
                ("a" * 64, TS, TS),
            )
        conn.rollback()

        # 合法链路
        _seed_job(conn, "jd-1")
        _seed_doc(conn, "doc-1")
        conn.execute("UPDATE documents SET job_id='jd-1' WHERE doc_id='doc-1'")
        conn.execute(
            "INSERT INTO evidence_spans(evidence_id, doc_id, field, quote, char_start, char_end, sha256, created_at) "
            "VALUES ('ev-1','doc-1','skills','q',0,1,?,?)",
            ("a" * 64, TS),
        )
        _seed_interview(conn, "iv-1")
        conn.execute(
            "INSERT INTO interview_messages(id, interview_id, turn_no, role, content, created_at) "
            "VALUES ('m-1','iv-1',1,'candidate','hi',?)",
            (TS,),
        )
        conn.commit()
        # evidence_spans 唯一约束
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO evidence_spans(evidence_id, doc_id, field, quote, char_start, char_end, sha256, created_at) "
                "VALUES ('ev-2','doc-1','skills','q2',0,1,?,?)",
                ("a" * 64, TS),
            )
        conn.rollback()
        # interview_messages 唯一约束 UNIQUE(interview_id, turn_no, role)
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO interview_messages(id, interview_id, turn_no, role, content, created_at) "
                "VALUES ('m-2','iv-1',1,'candidate','dup',?)",
                (TS,),
            )
        conn.rollback()

        # 删除 documents 记录会级联删除 evidence_spans；删除 job 记录会将 documents.job_id 置空（SET NULL）
        conn.execute("DELETE FROM documents WHERE doc_id='doc-1'")
        conn.commit()
        assert conn.execute("SELECT COUNT(*) FROM evidence_spans").fetchone()[0] == 0
        conn.execute("DELETE FROM jobs WHERE job_id='jd-1'")
        conn.commit()
        # 文档已删，另建一份引用 job 的文档验证 SET NULL
        _seed_job(conn, "jd-2")
        _seed_doc(conn, "doc-2")
        conn.execute("UPDATE documents SET job_id='jd-2' WHERE doc_id='doc-2'")
        conn.commit()
        conn.execute("DELETE FROM jobs WHERE job_id='jd-2'")
        conn.commit()
        assert conn.execute("SELECT job_id FROM documents WHERE doc_id='doc-2'").fetchone()["job_id"] is None
        # 删除 interview → messages 级联
        conn.execute("DELETE FROM interviews WHERE interview_id='iv-1'")
        conn.commit()
        assert conn.execute("SELECT COUNT(*) FROM interview_messages").fetchone()[0] == 0
    finally:
        conn.close()


def test_foreign_keys_pragma_actually_controls_enforcement(tmp_path):
    """PRAGMA foreign_keys=OFF 时不拦截孤儿，ON 时拦截 → 证明 ON 真实生效。"""
    db = tmp_path / "biz.sqlite"
    conn = init_business_schema_sync(db)
    conn.close()
    raw = sqlite3.connect(str(db))
    try:
        raw.execute("PRAGMA foreign_keys=OFF")
        raw.execute(
            "INSERT INTO evidence_spans(evidence_id, doc_id, field, quote, char_start, char_end, sha256, created_at) "
            "VALUES ('ev-off','missing','f','q',0,1,?,?)",
            ("a" * 64, TS),
        )
        raw.commit()
    finally:
        raw.close()

    conn_on = connect_sqlite_sync(db)
    try:
        assert conn_on.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        with pytest.raises(sqlite3.IntegrityError):
            conn_on.execute(
                "INSERT INTO evidence_spans(evidence_id, doc_id, field, quote, char_start, char_end, sha256, created_at) "
                "VALUES ('ev-on','missing','f','q',0,1,?,?)",
                ("a" * 64, TS),
            )
    finally:
        conn_on.close()


def test_hr_decisions_decision_check_four_values_and_reason_not_blank(tmp_path):
    db = tmp_path / "biz.sqlite"
    conn = init_business_schema_sync(db)
    try:
        for i, decision in enumerate(("通过", "待定", "驳回", "淘汰")):
            conn.execute(
                "INSERT INTO hr_decisions(decision_id, application_id, run_version, rerun_count, decision, reason, rerun_from, created_at) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (f"hr-{i}", "app-1", 1, 0, decision, "理由", "match_draft" if decision == "驳回" else None, TS),
            )
        conn.commit()
        for bad in ("maybe", "", "通过 ", "approved"):
            with pytest.raises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO hr_decisions(decision_id, application_id, run_version, rerun_count, decision, reason, created_at) "
                    "VALUES (?,?,?,?,?,?,?)",
                    (f"hr-bad-{bad}", "app-1", 1, 0, bad, "理由", TS),
                )
            conn.rollback()
        # reason 非空（空白字符串）
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO hr_decisions(decision_id, application_id, run_version, rerun_count, decision, reason, created_at) "
                "VALUES ('hr-blank','app-1',1,0,'通过','   ',?)",
                (TS,),
            )
        conn.rollback()
        # rerun_from 枚举值 CHECK
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO hr_decisions(decision_id, application_id, run_version, rerun_count, decision, reason, rerun_from, created_at) "
                "VALUES ('hr-rf-bad','app-1',1,0,'驳回','理由','bad',?)",
                (TS,),
            )
        conn.rollback()
        conn.execute(
            "INSERT INTO hr_decisions(decision_id, application_id, run_version, rerun_count, decision, reason, rerun_from, created_at) "
            "VALUES ('hr-rf2','app-1',1,0,'驳回','理由','extract_profile',?)",
            (TS,),
        )
        conn.commit()
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO hr_decisions(decision_id, application_id, run_version, rerun_count, decision, reason, rerun_from, created_at) "
                "VALUES ('hr-rf3','app-1',1,0,'驳回','理由','extract_profiley',?)",
                (TS,),
            )
        conn.rollback()
        assert conn.execute("SELECT COUNT(*) FROM hr_decisions").fetchone()[0] == 5
    finally:
        conn.close()


def test_interview_reports_hr_decision_terminal_three_values_and_reason_rules(tmp_path):
    db = tmp_path / "biz.sqlite"
    conn = init_business_schema_sync(db)
    try:
        for i, iv in enumerate(("iv-a", "iv-b", "iv-c", "iv-d", "iv-e", "iv-f")):
            _seed_interview(conn, iv)
        conn.commit()

        def insert_report(iv, decision, reason, rec="推荐", score=7.5):
            conn.execute(
                "INSERT INTO interview_reports(interview_id, final_report_json, recommendation, average_score, "
                "hr_decision, hr_reason, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?)",
                (iv, "{}", rec, score, decision, reason, TS, TS),
            )

        insert_report("iv-a", "通过", None)
        insert_report("iv-b", "待定", None)
        insert_report("iv-c", "淘汰", "综合不匹配")
        conn.commit()
        # 场景二终场仅三值：驳回/非法值拒绝
        for iv, decision, reason in (
            ("iv-d", "驳回", "x"),
            ("iv-e", "reject", "x"),
        ):
            with pytest.raises(sqlite3.IntegrityError):
                insert_report(iv, decision, reason)
            conn.rollback()
        # 淘汰必须给出非空理由
        with pytest.raises(sqlite3.IntegrityError):
            insert_report("iv-d", "淘汰", None)
        conn.rollback()
        with pytest.raises(sqlite3.IntegrityError):
            insert_report("iv-d", "淘汰", "   ")
        conn.rollback()
        # recommendation 与 average_score 的 CHECK 约束
        with pytest.raises(sqlite3.IntegrityError):
            insert_report("iv-f", None, None, rec="unknown")
        conn.rollback()
        with pytest.raises(sqlite3.IntegrityError):
            insert_report("iv-f", None, None, score=11)
        conn.rollback()
        # 主键：同一 interview 只能一份报告
        with pytest.raises(sqlite3.IntegrityError):
            insert_report("iv-a", None, None)
        conn.rollback()
        assert conn.execute("SELECT COUNT(*) FROM interview_reports").fetchone()[0] == 3
    finally:
        conn.close()


def test_questions_composite_foreign_key_and_enum_checks(tmp_path):
    db = tmp_path / "biz.sqlite"
    conn = init_business_schema_sync(db)
    try:
        _seed_job(conn, "jd-1")
        conn.commit()
        # 题单不存在 → 复合 FK 失败
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO questions(question_id, question_set_id, application_id, run_version, job_id, "
                "question, category, difficulty, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                ("q1", "qs-missing", "app-1", 1, "jd-1", "请介绍项目", "项目经历", "基础", TS, TS),
            )
        conn.rollback()
        _seed_question_set(conn, "qs-1", "app-1")
        conn.commit()
        # 合法插入
        conn.execute(
            "INSERT INTO questions(question_id, question_set_id, application_id, run_version, job_id, "
            "question, category, difficulty, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
            ("q1", "qs-1", "app-1", 1, "jd-1", "请介绍项目", "项目经历", "基础", TS, TS),
        )
        conn.commit()
        # 重复 PK（复合主键）失败
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO questions(question_id, question_set_id, application_id, run_version, job_id, "
                "question, category, difficulty, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                ("q1", "qs-1", "app-1", 1, "jd-1", "重复", "项目经历", "基础", TS, TS),
            )
        conn.rollback()
        # 难度/类别 CHECK
        for bad_diff, bad_cat in (("困难", "项目经历"), ("基础", "不存在类别")):
            with pytest.raises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO questions(question_id, question_set_id, application_id, run_version, job_id, "
                    "question, category, difficulty, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                    ("q2", "qs-1", "app-1", 1, "jd-1", "题", bad_cat, bad_diff, TS, TS),
                )
            conn.rollback()
        # 删除题单 → 题目级联删除
        conn.execute("DELETE FROM question_sets WHERE id='qs-1'")
        conn.commit()
        assert conn.execute("SELECT COUNT(*) FROM questions").fetchone()[0] == 0
    finally:
        conn.close()


def test_remaining_tables_constraints_and_not_null(tmp_path):
    db = tmp_path / "biz.sqlite"
    conn = init_business_schema_sync(db)
    try:
        # jobs 表：title 非空、min_degree CHECK、years_required >= 0
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO jobs(job_id, created_at, updated_at) VALUES ('j1',?,?)", (TS, TS)
            )
        conn.rollback()
        with pytest.raises(sqlite3.IntegrityError):
            _seed_job(conn, "j-deg", min_degree="phd")
        conn.rollback()
        with pytest.raises(sqlite3.IntegrityError):
            _seed_job(conn, "j-neg", years_required=-1)
        conn.rollback()
        _seed_job(conn, "j-ok")

        # candidates 表：degree_level CHECK 约束
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO candidates(candidate_id, degree_level, created_at, updated_at) VALUES ('c1','phd',?,?)",
                (TS, TS),
            )
        conn.rollback()
        conn.execute(
            "INSERT INTO candidates(candidate_id, degree_level, created_at, updated_at) VALUES ('c1','bachelor',?,?)",
            (TS, TS),
        )

        # documents: kind CHECK、sha256 长度、parse_status CHECK
        for sql, params in (
            (
                "INSERT INTO documents(doc_id, kind, sha256, created_at, updated_at) VALUES ('d1','video',?,?,?)",
                ("a" * 64, TS, TS),
            ),
            (
                "INSERT INTO documents(doc_id, kind, sha256, created_at, updated_at) VALUES ('d2','resume','short',?,?)",
                (TS, TS),
            ),
            (
                "INSERT INTO documents(doc_id, kind, sha256, parse_status, created_at, updated_at) VALUES ('d3','resume',?,'mystery',?,?)",
                ("a" * 64, TS, TS),
            ),
        ):
            with pytest.raises(sqlite3.IntegrityError):
                conn.execute(sql, params)
            conn.rollback()

        # evidence_spans: quote 非空、char_end > char_start
        _seed_doc(conn, "doc-1")
        conn.commit()
        for quote, s, e in (("   ", 0, 1), ("q", 5, 5), ("q", 5, 4), ("q", -1, 2)):
            with pytest.raises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO evidence_spans(evidence_id, doc_id, field, quote, char_start, char_end, sha256, created_at) "
                    "VALUES ('ev-bad', 'doc-1', 'f', ?, ?, ?, ?, ?)",
                    (quote, s, e, "a" * 64, TS),
                )
            conn.rollback()

        # decision_feedback 表：decision 四值 CHECK、reason_text 非空且默认空串
        for decision in ("通过", "待定", "驳回", "淘汰"):
            conn.execute(
                "INSERT INTO decision_feedback(feedback_id, decision_id, application_id, run_version, decision, created_at) "
                "VALUES (?,?,?,?,?,?)",
                (f"fb-{decision}", "hr-1", "app-1", 1, decision, TS),
            )
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO decision_feedback(feedback_id, decision_id, application_id, run_version, decision, created_at) "
                "VALUES ('fb-bad','hr-1','app-1',1,'unknown',?)",
                (TS,),
            )
        conn.rollback()

        # step_runs: mode CHECK、latency/tokens 非负
        conn.execute(
            "INSERT INTO step_runs(step_run_id, node, trace_id, mode, created_at) VALUES ('sr-1','hr_gate','t1','mock',?)",
            (TS,),
        )
        for bad_mode, latency, tokens in (
            ("turbo", None, None),
            ("mock", -1, None),
            ("mock", None, -1),
        ):
            with pytest.raises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO step_runs(step_run_id, node, trace_id, mode, latency_ms, tokens, created_at) "
                    "VALUES ('sr-bad',?,?,?,?,?,?)",
                    ("n", "t", bad_mode, latency, tokens, TS),
                )
            conn.rollback()

        # config_snapshots 已由触发器测试覆盖；question_stats 范围与 NOT NULL
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("INSERT INTO question_stats(question_id) VALUES ('q1')")
        conn.rollback()
        for col, bad in (
            ("used_count", -1),
            ("avg_score", 11),
            ("quality_score", 2),
            ("discrimination_proxy", 1.5),
        ):
            with pytest.raises(sqlite3.IntegrityError):
                conn.execute(
                    f"INSERT INTO question_stats(question_id, {col}, updated_at) VALUES ('q-bad', ?, ?)",
                    (bad, TS),
                )
            conn.rollback()
        conn.execute(
            "INSERT INTO question_stats(question_id, used_count, avg_score, discrimination_proxy, quality_score, updated_at) "
            "VALUES ('q1', 5, 7.5, 0.4, 0.8, ?)",
            (TS,),
        )
        # outbox: delivered 仅 0/1
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO outbox(event_id, application_id, run_version, event_type, payload_json, created_at, delivered) "
                "VALUES ('ev-1','app-1',1,'x','{}',?,2)",
                (TS,),
            )
        conn.rollback()
        # screening_runs 表：历史遗留字段的 CHECK 约束
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO screening_runs(application_id, run_version, status, created_at, updated_at) "
                "VALUES ('app-x', 1, 'weird', ?, ?)",
                (TS, TS),
            )
        conn.rollback()
        # match_reports 表：score_status CHECK 约束
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO match_reports(application_id, run_version, rerun_count, report_json, score_status, created_at) "
                "VALUES ('app-1',1,0,'{}','mystery',?)",
                (TS,),
            )
        conn.rollback()
        conn.commit()
    finally:
        conn.close()


def test_conflicting_transaction_rolls_back_cleanly(tmp_path):
    """P0-G1-5：冲突事务回滚后可恢复，不留下半截写入。"""
    db = tmp_path / "biz.sqlite"
    conn = init_business_schema_sync(db)
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            "INSERT INTO config_items(kind, logical_key, version, value_json, sha256, is_current, updated_at) "
            "VALUES ('settings','global',1,'{\"x\":1}',?,1,?)",
            ("a" * 64, TS),
        )
        conn.commit()
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            "UPDATE config_items SET is_current=0 WHERE kind='settings' AND logical_key='global' AND version=1"
        )
        conn.execute(
            "INSERT INTO config_items(kind, logical_key, version, value_json, sha256, is_current, updated_at) "
            "VALUES ('settings','global',2,'{\"x\":2}',?,1,?)",
            ("b" * 64, TS),
        )
        # 第二个 current=1 触发唯一索引冲突 → 整个事务回滚
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO config_items(kind, logical_key, version, value_json, sha256, is_current, updated_at) "
                "VALUES ('settings','global',3,'{\"x\":3}',?,1,?)",
                ("c" * 64, TS),
            )
        conn.rollback()
        rows = conn.execute(
            "SELECT version, is_current FROM config_items WHERE kind='settings' AND logical_key='global' ORDER BY version"
        ).fetchall()
        assert [(r["version"], r["is_current"]) for r in rows] == [(1, 1)]
        # 回滚后可继续正常写入
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            "UPDATE config_items SET is_current=0 WHERE kind='settings' AND logical_key='global' AND version=1"
        )
        conn.execute(
            "INSERT INTO config_items(kind, logical_key, version, value_json, sha256, is_current, updated_at) "
            "VALUES ('settings','global',2,'{\"x\":2}',?,1,?)",
            ("b" * 64, TS),
        )
        conn.commit()
        rows = conn.execute(
            "SELECT version, is_current FROM config_items WHERE kind='settings' AND logical_key='global' ORDER BY version"
        ).fetchall()
        assert [(r["version"], r["is_current"]) for r in rows] == [(1, 0), (2, 1)]
    finally:
        conn.close()


def test_business_schema_contains_all_table_definitions():
    schema = BUSINESS_SCHEMA
    for table in BUSINESS_TABLES:
        assert f"CREATE TABLE IF NOT EXISTS {table}" in schema, table
    assert "ux_config_items_current" in schema
    assert "PRAGMA" not in schema  # PRAGMA 由连接函数设置，不在 DDL 中
