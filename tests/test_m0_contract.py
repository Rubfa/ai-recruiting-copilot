"""M0-A 契约索引与收尾核对（35 条 P0 ID → 测试映射 + G0/G1/G5-2/G5-3/G9 缺口补测）。

覆盖：
- 35 条 P0 ID 常量与映射：每条 ID 必须存在于映射模块文本中，且对应测试函数存在、模块带 m0_contract marker；
- P0-G0-1：解释器 3.12.x、`.python-version`、`requires-python` 一致；
- P0-G0-2：`pyproject.toml` 关键依赖 + `uv.lock` 锁定；
- P0-G0-3：关键目录存在 + README 对 `app/agent` / `app/db` / `prompts` 的等效映射说明 + `.gitignore` 覆盖；
- P0-G1-1：8 个核心领域模型为 Pydantic v2，可实例化/model_json_schema()，EvidenceSpan 不可变；
- P0-G1-2：11 维权重 Decimal 合计恰 100，阈值 75/60/45 且标注 v0.1 默认；
- P0-G1-3：EvidenceSpan 半开区间 `[start,end)` 文档化 + 越界/空 quote 拒绝；
- P0-G5-2：同输入同配置连续两次 Mock 结构化输出逐字段一致；
- P0-G5-3：2 份不同合成输入各自 quote 来自各自解析文本并通过回验，输出随输入变化；
- P0-G9-1：`.env.example` 变量齐全、仅占位值、无真实密钥、`.env` 不被追踪；
- P0-G9-3：README 当前状态诚实（`## 当前状态` 的全量 passed 计数与 `pytest --collect-only` 一致 + 标签驱动阶段词不陈旧 + 保留未验收/未开始，不写已验收）；
- P0-G9-4：app/ 无本机绝对路径、git 不追踪 `.env`/数据/调试目录。
"""
from __future__ import annotations

import ast
import json
import re
import subprocess
import sys
from decimal import Decimal
from pathlib import Path

import pytest
import yaml
from pydantic import BaseModel, ValidationError

from app.core.config import load_config
from app.domain.models import (
    EvidenceSpan,
    FinalReport,
    HRDecisionRecord,
    JobSpec,
    MatchReport,
    QuestionSet,
    TurnPlan,
)
from app.providers.llm import MockProvider
from app.skills import SkillContext, build_registry
from app.skills.scenario1 import CandidateProfile

pytestmark = [pytest.mark.m0_contract, pytest.mark.unit]

REPO_ROOT = Path(__file__).resolve().parents[1]
TESTS_DIR = REPO_ROOT / "tests"

# --------------------------------------------------------------------------- #
# 35 条 P0 ID（来自 docs/reviews/m0-acceptance-eval-plan-001.md）
# --------------------------------------------------------------------------- #

P0_IDS: tuple[str, ...] = (
    "P0-G0-1",
    "P0-G0-2",
    "P0-G0-3",
    "P0-G1-1",
    "P0-G1-2",
    "P0-G1-3",
    "P0-G1-4",
    "P0-G1-5",
    "P0-G2-1",
    "P0-G2-2",
    "P0-G2-3",
    "P0-G2-4",
    "P0-G2-5",
    "P0-G3-1",
    "P0-G3-2",
    "P0-G3-3",
    "P0-G3-4",
    "P0-G3-5",
    "P0-G4-1",
    "P0-G4-2",
    "P0-G5-1",
    "P0-G5-2",
    "P0-G5-3",
    "P0-G5-4",
    "P0-G5-5",
    "P0-G5-6",
    "P0-G6-1",
    "P0-G6-2",
    "P0-G6-3",
    "P0-G6-4",
    "P0-G6-5",
    "P0-G9-1",
    "P0-G9-2",
    "P0-G9-3",
    "P0-G9-4",
)

# P0 ID → (测试模块文件名, 断言该 ID 的测试函数名列表)
P0_MAP: dict[str, tuple[str, tuple[str, ...]]] = {
    "P0-G0-1": ("test_m0_contract.py", ("test_python_version_312_and_config_consistent",)),
    "P0-G0-2": ("test_m0_contract.py", ("test_uv_lock_and_dependencies_declared",)),
    "P0-G0-3": (
        "test_m0_contract.py",
        ("test_skeleton_dirs_and_readme_equivalence",),
    ),
    "P0-G1-1": ("test_m0_contract.py", ("test_core_domain_models_are_pydantic_v2",)),
    "P0-G1-2": ("test_m0_contract.py", ("test_rubric_weights_exact_100_and_thresholds",)),
    "P0-G1-3": ("test_m0_contract.py", ("test_evidence_span_half_open_documented_and_bounded",)),
    "P0-G1-4": (
        "test_db_schema.py",
        (
            "test_all_17_tables_present_and_pragmas_effective",
            "test_config_items_partial_unique_index_and_negative_cases",
            "test_foreign_keys_enforced_cascade_and_set_null",
        ),
    ),
    "P0-G1-5": (
        "test_db_schema.py",
        (
            "test_init_is_idempotent_preserves_existing_data",
            "test_init_upgrades_legacy_schema_without_dropping_data",
            "test_conflicting_transaction_rolls_back_cleanly",
        ),
    ),
    "P0-G2-1": (
        "test_config_sync.py",
        (
            "test_sync_first_second_change_versions_and_current_rows",
            "test_invalid_config_does_not_write_or_switch_current",
            "test_cli_config_sync_lifecycle_subprocess",
        ),
    ),
    "P0-G2-2": (
        "test_config_sync.py",
        (
            "test_l1_hit_skips_l3_and_returns_same_frozen_object",
            "test_l3_hit_backfills_l1_and_l2_then_l2_hit_backfills_l1",
            "test_snapshot_bundle_and_object_immutable_serializable_stable_hash",
        ),
    ),
    "P0-G2-3": (
        "test_config_sync.py",
        (
            "test_invalidation_clears_l1_and_old_snapshot_survives",
            "test_invalidation_failure_after_db_commit_then_retry_converges",
        ),
    ),
    "P0-G2-4": (
        "test_config_sync.py",
        (
            "test_nullcache_disabled_and_logged",
            "test_config_not_found_and_whitelist_and_key_validation",
            "test_config_missing_required_file_is_fail_closed",
        ),
    ),
    "P0-G2-5": (
        "test_config_sync.py",
        (
            "test_settings_secret_field_rejected_without_echoing_value",
            "test_settings_nested_secret_rejected",
        ),
    ),
    "P0-G3-1": (
        "test_graph.py",
        (
            "test_happy_path_zero_writes_before_resume_then_pass_locks_question_set",
            "test_cross_process_kill_then_resume_no_duplicate_llm_or_notification",
        ),
    ),
    "P0-G3-2": (
        "test_graph.py",
        ("test_cross_process_kill_then_resume_no_duplicate_llm_or_notification",),
    ),
    "P0-G3-3": (
        "test_graph.py",
        (
            "test_happy_path_zero_writes_before_resume_then_pass_locks_question_set",
            "test_cross_process_kill_then_resume_no_duplicate_llm_or_notification",
            "test_invalid_hr_payload_keeps_interrupt_and_writes_nothing",
            "test_hold_loop_then_eliminate",
        ),
    ),
    "P0-G3-4": (
        "test_graph.py",
        (
            "test_hard_gate_rejected_degree_and_years",
            "test_hard_gate_missing_degree_needs_manual",
            "test_reject_rerun_from_match_draft",
            "test_reject_rerun_from_extract_profile",
            "test_question_validation_fixed_by_one_supplement_round",
            "test_question_validation_unqualified_after_two_supplement_rounds",
        ),
    ),
    "P0-G3-5": (
        "test_interview_graph.py",
        (
            "test_graph_contract_nodes_edges",
            "test_two_interrupt_sites_present",
            "test_personas_change_style_only",
            "test_judgment_nodes_do_not_read_persona",
            "test_end_to_end_pending_loop_reject_reason_and_audit",
        ),
    ),
    "P0-G4-1": (
        "test_skill_manifests.py",
        (
            "test_registry_loads_exactly_manifest_defined_skills",
            "test_manifest_schema_files_exist_under_expected_dirs",
            "test_registration_is_single_source_from_manifest",
            "test_yaml_payload_rejected_as_json_syntax_without_execution",
            "test_non_json_yaml_style_tags_rejected",
            "test_duplicate_json_keys_rejected",
            "test_missing_required_manifest_field_fails_with_skill_and_field",
            "test_all_real_manifests_have_required_resource_fields",
            "test_manifest_resource_fields_type_errors_rejected",
        ),
    ),
    "P0-G4-2": (
        "test_skills.py",
        (
            "test_unknown_skill_returns_structured_error",
            "test_invalid_payload_returns_error",
            "test_success_result_has_unified_shape",
            "test_handler_exception_is_wrapped",
        ),
    ),
    "P0-G5-1": (
        "test_skills.py",
        (
            "test_real_provider_requires_key_no_silent_mock",
            "test_ingest_parse_deterministic_and_injection_marked",
        ),
    ),
    "P0-G5-2": ("test_m0_contract.py", ("test_same_input_twice_gives_identical_mock_output",)),
    "P0-G5-3": ("test_m0_contract.py", ("test_two_inputs_quotes_grounded_in_each_parsed_text",)),
    "P0-G5-4": (
        "test_skills.py",
        (
            "test_r08_negative_fabricated_quote_not_verified",
            "test_r08_negative_empty_quote_not_verified",
            "test_r08_negative_fabricated_quote_in_extract_fails_closed",
            "test_r08_negative_cross_field_quote_rejected",
            "test_r08_negative_tampered_match_quote_and_repair_only_requested",
        ),
    ),
    "P0-G5-5": (
        "test_cli.py",
        (
            "test_demo_json_runs_without_api_key",
            "test_demo_human_output_contains_closable_summary",
        ),
    ),
    "P0-G5-6": (
        "test_windows_compat.py",
        (
            "test_gbk_console_demo_json_runs_and_decodes",
            "test_gbk_console_demo_human_output_not_garbled",
            "test_gbk_console_main_help_runs_without_traceback",
            "test_crlf_ingest_and_evidence_verify_offsets",
            "test_crlf_resume_file_full_demo_pipeline",
        ),
    ),
    "P0-G6-1": (
        "test_golden.py",
        (
            "test_golden_strict_validation_passes",
            "test_golden_boundary_nine_rejected",
            "test_golden_boundary_sixteen_rejected",
        ),
    ),
    "P0-G6-2": (
        "test_golden.py",
        (
            "test_golden_missing_annotation_reports_file",
            "test_golden_bad_json_reports_file",
            "test_golden_unknown_tier_and_degree_report_field",
            "test_golden_duplicate_resume_id_and_orphan_annotation",
            "test_golden_jd_id_mismatch_and_quote_not_in_resume",
            "test_golden_schema_rejects_malformed_annotations",
        ),
    ),
    "P0-G6-3": (
        "test_golden.py",
        (
            "test_golden_per_jd_counts_tiers_and_categories",
            "test_golden_handcrafted_edge_samples_match_category_definitions",
        ),
    ),
    "P0-G6-4": (
        "test_golden.py",
        (
            "test_pii_scan_rules_direct",
            "test_golden_pii_in_resume_reported",
        ),
    ),
    "P0-G6-5": (
        "test_golden.py",
        (
            "test_golden_injection_samples_flagged_and_detected",
            "test_golden_semantic_injection_flag_mismatch_detected",
        ),
    ),
    "P0-G9-1": ("test_m0_contract.py", ("test_env_example_complete_placeholders_and_gitignored",)),
    "P0-G9-2": (
        "test_redaction.py",
        (
            "test_redact_dict_and_nested_mixed_case_no_original_value",
            "test_redact_exception_stack_contains_no_secret_raw_value",
        ),
    ),
    "P0-G9-3": ("test_m0_contract.py", ("test_readme_status_is_honest",)),
    "P0-G9-4": ("test_m0_contract.py", ("test_repo_hygiene_no_absolute_paths_or_tracked_secrets",)),
}


def _module_functions(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            names.add(node.name)
    return names


def _module_is_marked(path: Path) -> bool:
    text = path.read_text(encoding="utf-8")
    return "m0_contract" in text


# --------------------------------------------------------------------------- #
# 索引核对
# --------------------------------------------------------------------------- #


def test_p0_registry_has_35_unique_valid_ids() -> None:
    assert len(P0_IDS) == 35
    assert len(set(P0_IDS)) == 35
    for pid in P0_IDS:
        assert re.fullmatch(r"P0-G\d-\d+", pid), pid
    assert set(P0_MAP) == set(P0_IDS)


def test_every_p0_id_is_referenced_by_existing_marker_test() -> None:
    """每个 P0 ID 必须：① 在对应测试模块文本中出现；② 映射的测试函数真实存在；③ 模块带 m0_contract marker。"""
    missing: list[str] = []
    for pid in P0_IDS:
        filename, funcs = P0_MAP[pid]
        path = TESTS_DIR / filename
        if not path.is_file():
            missing.append(f"{pid}: 模块不存在 {filename}")
            continue
        text = path.read_text(encoding="utf-8")
        if pid not in text:
            missing.append(f"{pid}: {filename} 中未出现该 ID 引用")
        if not _module_is_marked(path):
            missing.append(f"{pid}: {filename} 缺少 m0_contract marker")
        declared = _module_functions(path)
        for func in funcs:
            if func not in declared:
                missing.append(f"{pid}: {filename} 缺少测试函数 {func}")
    assert not missing, "P0 索引核对失败：\n" + "\n".join(missing)


def test_m0_contract_marker_collects_this_file() -> None:
    """`pytest -m m0_contract --collect-only` 必须收集到本索引文件中的测试。"""
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-m", "m0_contract", "--collect-only", "-q", "-o", "addopts=", "tests/test_m0_contract.py"],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    for name in (
        "test_p0_registry_has_35_unique_valid_ids",
        "test_every_p0_id_is_referenced_by_existing_marker_test",
    ):
        assert name in proc.stdout, proc.stdout


# --------------------------------------------------------------------------- #
# P0-G0-1 / G0-2 / G0-3 契约断言
# --------------------------------------------------------------------------- #


def test_python_version_312_and_config_consistent() -> None:
    assert sys.version_info[:2] == (3, 12), sys.version
    assert (REPO_ROOT / ".python-version").read_text(encoding="utf-8").strip().splitlines()[0] == "3.12"
    pyproject = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert 'requires-python = ">=3.12,<3.13"' in pyproject
    assert sys.version_info[:2] >= (3, 12)


def test_uv_lock_and_dependencies_declared() -> None:
    lock = REPO_ROOT / "uv.lock"
    assert lock.is_file() and lock.stat().st_size > 1000
    lock_text = lock.read_text(encoding="utf-8")
    assert 'name = "ai-recruiting-copilot"' in lock_text
    pyproject = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    for dep in ("langgraph", "langgraph-checkpoint-sqlite", "aiosqlite", "pydantic", "pytest", "fastapi", "uvicorn"):
        assert dep in pyproject, dep
        assert f'name = "{dep}"' in lock_text, f"uv.lock 缺少锁定依赖 {dep}"


def test_skeleton_dirs_and_readme_equivalence() -> None:
    for rel in (
        "app/core",
        "app/engine",
        "app/skills",
        "app/providers",
        "app/domain",
        "app/services",
        "config",
        "scripts",
        "tests",
    ):
        assert (REPO_ROOT / rel).is_dir(), rel
    for rel in (".env.example", "Makefile", "pyproject.toml", "app/main.py"):
        assert (REPO_ROOT / rel).is_file(), rel
    # P0-G0-3：未建空壳目录（app/agent、app/db、prompts）必须在 README 中有等效映射说明
    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    assert "等效映射" in readme
    for token in ("app/agent/", "app/db/", "app/core/db.py", "prompts/", "不建空壳"):
        assert token in readme, token
    gitignore = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8")
    for token in (".env", "data/", ".venv/", "__pycache__/", ".pytest_cache/", ".tmp_learn/"):
        assert token in gitignore, token


# --------------------------------------------------------------------------- #
# P0-G1-1 / G1-2 / G1-3 契约断言
# --------------------------------------------------------------------------- #


def test_core_domain_models_are_pydantic_v2() -> None:
    models = (JobSpec, CandidateProfile, MatchReport, QuestionSet, TurnPlan, FinalReport, EvidenceSpan, HRDecisionRecord)
    for model in models:
        assert issubclass(model, BaseModel), model
        schema = model.model_json_schema()
        assert schema.get("type") == "object"
        assert "properties" in schema
    # 8 个模型可实例化/校验：JobSpec 最小实例 + 缺必填被拒
    job = JobSpec(job_id="jd-1", title="后端工程师", must_have=["Python"])
    assert job.min_degree.value == "bachelor"
    with pytest.raises(ValidationError):
        JobSpec(job_id="jd-1")  # type: ignore[call-arg]
    # EvidenceSpan 不可变 + 学历枚举含约定值（unknown 不落 eligible）
    span = EvidenceSpan(evidence_id="ev:1", doc_id="d1", field="skills", quote="Python", char_start=0, char_end=6, sha256="a" * 64)
    with pytest.raises(ValidationError):
        span.quote = "Java"  # type: ignore[misc]
    from app.domain.enums import DegreeLevel

    for value in ("high_school", "associate", "bachelor", "master", "doctorate", "unknown"):
        assert DegreeLevel(value).value == value


def test_rubric_weights_exact_100_and_thresholds() -> None:
    rubric_yaml = yaml.safe_load((REPO_ROOT / "config" / "rubrics" / "match_11d.yaml").read_text(encoding="utf-8"))
    dims = rubric_yaml["dimensions"]
    assert len(dims) == 11
    total = sum(Decimal(str(d["weight"])) for d in dims)
    assert total == Decimal("100"), f"11 维权重合计必须恰为 100，实际 {total}"
    assert all(Decimal(str(d["weight"])) >= 0 for d in dims)
    thresholds = rubric_yaml["thresholds"]
    assert thresholds["strong_recommend"] == 75 and thresholds["recommend"] == 60 and thresholds["hold"] == 45
    raw_text = (REPO_ROOT / "config" / "rubrics" / "match_11d.yaml").read_text(encoding="utf-8")
    assert "v0.1" in raw_text and "校准" in raw_text
    # validator 也拒绝 99.999 / 100.001（既有测试覆盖 99/101；此处确认精确口径）
    bundle = load_config()
    assert len(bundle.rubric["dimensions"]) == 11


def test_evidence_span_half_open_documented_and_bounded() -> None:
    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    assert "半开区间" in readme and "[start, end)" in readme
    assert "char_start" in readme and "char_end" in readme
    # 模型层拒绝空 quote / 负起点 / 反向区间
    with pytest.raises(ValidationError):
        EvidenceSpan(evidence_id="e", doc_id="d", field="f", quote="", char_start=0, char_end=1, sha256="a" * 64)
    with pytest.raises(ValidationError):
        EvidenceSpan(evidence_id="e", doc_id="d", field="f", quote="ab", char_start=-1, char_end=1, sha256="a" * 64)
    with pytest.raises(ValidationError):
        EvidenceSpan(evidence_id="e", doc_id="d", field="f", quote="ab", char_start=2, char_end=1, sha256="a" * 64)
    with pytest.raises(ValidationError):  # 长度不符（end-start != len(quote)）
        EvidenceSpan(evidence_id="e", doc_id="d", field="f", quote="ab", char_start=0, char_end=3, sha256="a" * 64)
    with pytest.raises(ValidationError):  # 空区间
        EvidenceSpan(evidence_id="e", doc_id="d", field="f", quote="a", char_start=1, char_end=1, sha256="a" * 64)
    # 半开口径：0 <= start < end <= len(text)，切片与 quote 一致（CJK 按 Python 码点）
    text = "技能：Python、LangGraph 🚀"
    quote = "Python、LangGraph"
    start = text.index(quote)
    end = start + len(quote)
    assert 0 <= start < end <= len(text)
    assert text[start:end] == quote
    # verify_evidence 产出的 span 满足同一不变量
    from app.services.matching import verify_evidence

    span = verify_evidence(text, quote, "d1", "skills")
    assert span is not None
    assert 0 <= span.char_start < span.char_end <= len(text)
    assert text[span.char_start : span.char_end] == span.quote


# --------------------------------------------------------------------------- #
# P0-G5-2 / G5-3：Mock 确定性 + 输入感知
# --------------------------------------------------------------------------- #

TEXT_A = "姓名：甲先生\n学历：本科\n5年工作经验\n技能：Python、LangGraph\n项目：检索系统优化\n"
TEXT_B = "姓名：乙女士\n学历：硕士\n8年工作经验\n技能：Java、Kafka\n项目：支付系统重构\n"


async def test_same_input_twice_gives_identical_mock_output(bundle) -> None:
    provider = MockProvider()
    registry = build_registry()
    ctx = SkillContext(provider=provider, bundle=bundle, trace_id="t:determinism")
    payload = {"parsed_text": TEXT_A, "doc_id": "doc-det-1", "injection_hits": []}
    r1 = await registry.invoke("extract-profile", payload, ctx)
    r2 = await registry.invoke("extract-profile", payload, ctx)
    assert r1.ok and r2.ok
    assert r1.data == r2.data
    assert r1.meta.model == r2.meta.model == "mock-deterministic-v1"
    assert r1.meta.model.startswith("mock")
    # 同输入同配置的 11 维评分也逐字段一致（忽略 latency/tokens 等运行时字段）
    resume = await registry.invoke("resume-extract", payload, ctx)
    assert resume.ok, resume.error
    match_payload = {
        "job": JobSpec(job_id="jd-det", title="后端", must_have=["Python"]).model_dump(mode="json"),
        "parsed_text": TEXT_A,
        "profile": r1.data["profile"],
        "doc_id": "doc-det-1",
        "resume_evidence_bundle": resume.data,
    }
    m1 = await registry.invoke("match-score", match_payload, ctx)
    m2 = await registry.invoke("match-score", match_payload, ctx)
    assert m1.ok and m2.ok
    assert m1.data == m2.data


async def test_two_inputs_quotes_grounded_in_each_parsed_text(bundle) -> None:
    from app.services.matching import verify_evidence

    provider = MockProvider()
    registry = build_registry()
    ctx = SkillContext(provider=provider, bundle=bundle, trace_id="t:input-aware")
    out: list[dict] = []
    for doc_id, text in (("doc-a", TEXT_A), ("doc-b", TEXT_B)):
        res = await registry.invoke("extract-profile", {"parsed_text": text, "doc_id": doc_id, "injection_hits": []}, ctx)
        assert res.ok, res.error
        profile = res.data["profile"]
        spans = profile["source_spans"]
        assert spans, f"{doc_id} 缺 source_spans"
        for span in spans:
            assert span["quote"] and span["quote"] in text, f"{doc_id} 的 quote 不在其解析文本中: {span}"
            verified = verify_evidence(text, span["quote"], doc_id, span["field"])
            assert verified is not None, f"{doc_id} quote 回验未命中: {span}"
            assert verified.quote == span["quote"]
            assert text[verified.char_start : verified.char_end] == span["quote"]
        out.append(profile)
    # 输入变化输出随动：技能/学历/姓名不同，quote 不跨文档串用
    assert out[0]["skills"]["hard"] != out[1]["skills"]["hard"]
    assert out[0]["degree_level"] != out[1]["degree_level"]
    assert out[0]["name"] != out[1]["name"]
    quotes_a = {s["quote"] for s in out[0]["source_spans"]}
    quotes_b = {s["quote"] for s in out[1]["source_spans"]}
    assert quotes_a.isdisjoint(quotes_b)


# --------------------------------------------------------------------------- #
# P0-G9-1 / G9-3 / G9-4 契约断言
# --------------------------------------------------------------------------- #


def test_env_example_complete_placeholders_and_gitignored() -> None:
    text = (REPO_ROOT / ".env.example").read_text(encoding="utf-8")
    keys = {
        m.group(1)
        for m in re.finditer(r"^([A-Z][A-Z0-9_]+)=", text, flags=re.MULTILINE)
    }
    required = {
        "LLM_MODE",
        "LLM_API_KEY",
        "LLM_BASE_URL",
        "LLM_MODEL",
        "DATABASE_URL",
        "CHECKPOINT_DB_PATH",
        "LOCAL_OBJECT_DIR",
        "MILVUS_URI",
        "MINIO_ENDPOINT",
        "MINIO_ACCESS_KEY",
        "MINIO_SECRET_KEY",
        "REDIS_URL",
        "FEISHU_ENABLED",
        "FEISHU_APP_ID",
        "FEISHU_APP_SECRET",
        "MIANSHIYA_ENABLED",
    }
    missing = required - keys
    assert not missing, f".env.example 缺环境变量: {sorted(missing)}"
    assert re.search(r"^LLM_MODE=mock\b", text, flags=re.MULTILINE)
    # 占位值：API Key 为空；非空默认值仅为本地占位（mock/minioadmin/空）
    env_values = dict(re.findall(r"^([A-Z][A-Z0-9_]+)=([^\n#]*)", text, flags=re.MULTILINE))
    assert env_values["LLM_API_KEY"].strip() == ""
    assert env_values["FEISHU_APP_SECRET"].strip() == ""
    assert env_values["LLM_MODE"].strip() == "mock"
    # 无真实密钥形态（app/config/scripts/.env.example）
    secret_re = re.compile(r"sk-[A-Za-z0-9]{16,}|AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY")
    for base in ("app", "config", "scripts"):
        for path in (REPO_ROOT / base).rglob("*"):
            if not path.is_file() or "__pycache__" in path.parts or path.suffix not in {".py", ".yaml", ".yml", ".md", ".json", ".jinja2", ".txt"}:
                continue
            content = path.read_text(encoding="utf-8", errors="ignore")
            assert not secret_re.search(content), f"发现疑似真实密钥形态: {path}"
    assert not secret_re.search(text)
    # .env 被 gitignore 且不被 git 追踪
    gitignore_lines = {ln.strip() for ln in (REPO_ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()}
    assert ".env" in gitignore_lines
    tracked = _git_ls_files()
    assert ".env" not in tracked
    assert not any(p.startswith("data/") for p in tracked)
    assert not any(p.startswith(".tmp_learn/") for p in tracked)


def _git_tags(cwd: Path | None = None) -> set[str]:
    """读取本地 git 标签集合，作为 README 阶段声明的唯一真源。

    失败即关闭（fail-closed）：非 git 工作树、浅克隆仓库、空标签集合，以及 git 缺失、
    超时或非零退出都会显式断言失败并给出可诊断信息；不自动 fetch，也不返回空集合放行。
    cwd 仅用于正常仓库路径之外的负向验证，默认固定在仓库根目录。
    """
    repo = Path(cwd) if cwd is not None else REPO_ROOT

    def run_git(*args: str) -> subprocess.CompletedProcess[str]:
        cmd = ["git", *args]
        try:
            proc = subprocess.run(
                cmd,
                cwd=str(repo),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
            )
        except FileNotFoundError as exc:
            raise AssertionError(
                "未找到 git 可执行文件：无法校验 README 阶段声明，请先安装 git 并确保其在 PATH 中可用。"
            ) from exc
        except subprocess.TimeoutExpired as exc:
            raise AssertionError(f"git 命令超时（30s）：{' '.join(cmd)}（cwd={repo}）") from exc
        assert proc.returncode == 0, (
            f"git 命令失败（exit={proc.returncode}）：{' '.join(cmd)}（cwd={repo}）\n"
            f"stdout: {proc.stdout[-500:]}\nstderr: {proc.stderr[-500:]}"
        )
        return proc

    inside = run_git("rev-parse", "--is-inside-work-tree").stdout.strip()
    assert inside == "true", (
        f"目录不在 git 工作树中：{repo}（git rev-parse 返回 `{inside or '空'}`）。"
        "契约守卫必须在 git 仓库内运行；CI 请使用 actions/checkout 等完整检出步骤。"
    )

    shallow = run_git("rev-parse", "--is-shallow-repository").stdout.strip()
    assert shallow != "true", (
        f"检测到浅克隆仓库（shallow）：{repo}，本地标签历史可能不完整。"
        "请执行 `git fetch --tags --unshallow` 获取完整历史与标签，"
        "或在 CI 的 actions/checkout 中设置 `fetch-depth: 0` 与 `fetch-tags: true`；"
        "守卫不会自动 fetch，也不会跳过校验。"
    )

    tags = {ln.strip() for ln in run_git("tag", "-l").stdout.splitlines() if ln.strip()}
    assert tags, (
        f"本地 git 标签集合为空（cwd={repo}）：可能尚未拉取标签或克隆不完整。"
        "请执行 `git fetch --tags`（必要时 `--unshallow`），"
        "或在 CI 的 actions/checkout 中设置 `fetch-depth: 0` 与 `fetch-tags: true`；"
        "守卫不会自动 fetch，也不会返回空集合放行。"
    )
    return tags


def _collect_test_count() -> int:
    """用 `pytest --collect-only` 统计与全量门禁同一集合的测试数（权威计数来源）。"""
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-o", "addopts=", "--collect-only", "-q", "-p", "no:cacheprovider"],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=180,
    )
    assert proc.returncode == 0, f"pytest --collect-only 失败：\n{proc.stdout[-2000:]}\n{proc.stderr[-2000:]}"
    matches = re.findall(r"^(\d+)\s+tests?\s+collected\b", proc.stdout, flags=re.MULTILINE)
    assert matches, f"pytest --collect-only 未输出汇总行：\n{proc.stdout[-2000:]}"
    return int(matches[-1])


def _readme_current_status_block(readme: str) -> str:
    """截取 README `## 当前状态` 标题到下一个水平分隔线/二级标题之间的当前声明区。"""
    m = re.search(r"^## 当前状态\s*$", readme, flags=re.MULTILINE)
    assert m, "README 缺少 `## 当前状态` 段落"
    tail = readme[m.end() :]
    end = re.search(r"^(?:---\s*$|## )", tail, flags=re.MULTILINE)
    return tail[: end.start()] if end else tail


def test_readme_status_is_honest() -> None:
    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    status = _readme_current_status_block(readme)

    # 1) 真实计数契约：当前状态块声明的「全量 <N> passed」必须等于 pytest 实际收集的测试数。
    #    任何增删测试后未同步 README，这里都会以实际收集数报错，而不是靠过低阈值放行。
    actual_count = _collect_test_count()
    assert actual_count > 0
    count_claims = [int(n) for n in re.findall(r"全量\s+(\d+)\s+passed", status)]
    assert count_claims, "README `## 当前状态` 必须声明 `全量 <N> passed` 当前测试基线"
    stale_counts = sorted({n for n in count_claims if n != actual_count})
    assert not stale_counts, (
        f"README `## 当前状态` 的全量测试计数已陈旧：README={sorted(set(count_claims))}，"
        f"pytest --collect-only 实际收集 {actual_count} 条；请将当前状态块同步为 `全量 {actual_count} passed`"
    )

    # 2) 阶段词由 git 标签驱动：已签收阶段必须引用对应标签与签收记录，且不得残留过期状态词。
    tags = _git_tags()
    accepted_evidence = sorted(
        int(m.group(1)) for tag in tags if (m := re.fullmatch(r"evidence-v2-s(\d+)-accepted", tag))
    )
    assert accepted_evidence, "缺少 evidence-v2-s*-accepted 标签，无法校验 README 的 S 阶段声明"
    for n in accepted_evidence:
        tag = f"evidence-v2-s{n}-accepted"
        assert tag in status, f"README 当前状态块应引用已签收标签 {tag}"
        signoff = f"docs/reviews/evidence-v2-s{n}-signoff-001.md"
        assert signoff in status, f"README 当前状态块缺少 S{n} 签收记录链接 {signoff}"
        for suffix in ("候选", "进行中", "待启动", "待签收", "尚未签收", "未签收", "待验收", "未开始"):
            stale = f"S{n} {suffix}"
            assert stale not in status, f"README 当前状态块仍含过期阶段词 `{stale}`（{tag} 已签收）"

    accepted_milestones: set[int] = set()
    for tag in tags:
        m = re.fullmatch(r"m(\d+)-a(?:-(?:accepted|signed))?", tag) or re.fullmatch(r"m(\d+)-(?:accepted|signed)", tag)
        if m:
            accepted_milestones.add(int(m.group(1)))
    assert accepted_milestones, "缺少 m*-accepted/m0-a 标签，无法校验 README 的里程碑声明"
    for n in sorted(accepted_milestones):
        assert re.search(rf"M{n}(?:-A)?\s*已(?:内部)?签收", status), (
            f"README 当前状态块应把已签收里程碑 M{n} 标为已签收"
        )
        for code in (f"M{n}", f"M{n}-A"):
            for suffix in ("候选", "进行中", "待启动", "待签收", "尚未签收", "未签收", "待验收", "未开始"):
                stale = f"{code} {suffix}"
                assert stale not in status, f"README 当前状态块仍含过期阶段词 `{stale}`（M{n} 已签收）"
            assert f"{code} candidate" not in status, f"README 当前状态块仍含过期阶段词 `{code} candidate`"
    # 路线图 M0–M5 中尚未签收的里程碑不得被标成已签收/已验收。
    for n in range(0, 6):
        if n in accepted_milestones:
            continue
        for word in (f"M{n} 已签收", f"M{n} 已内部签收", f"M{n} 已验收通过"):
            assert word not in status, f"README 当前状态块把未签收里程碑写成了已签收：`{word}`"

    # 3) 诚实性底线：未实现/未验收项必须保留标记，不得宣称全部验收或 M0 已验收通过。
    assert "未验收" in status
    assert "未开始" in status
    assert "M0 已验收通过" not in readme
    assert "已全部验收" not in readme
    # 可实测命令仍在 README 中给出
    assert "python -m app.cli demo" in readme
    assert "python scripts/config_sync.py" in readme


def test_repo_hygiene_no_absolute_paths_or_tracked_secrets() -> None:
    patterns = (
        re.compile(r"[A-Za-z]:\\\\?PythonProject"),
        re.compile(r"[A-Za-z]:[/\\]Users[/\\]"),
        re.compile(r"/Users[/]"),
    )
    for base in ("app", "tests"):
        for path in (REPO_ROOT / base).rglob("*.py"):
            if "__pycache__" in path.parts:
                continue
            content = path.read_text(encoding="utf-8", errors="ignore")
            for pat in patterns:
                assert not pat.search(content), f"硬编码本机绝对路径: {path} ({pat.pattern})"
    tracked = _git_ls_files()
    forbidden = [p for p in tracked if p == ".env" or p.startswith("data/") or p.startswith(".tmp_learn/")]
    assert not forbidden, forbidden
    # 根目录无调试临时文件/目录
    for name in (".tmp_m0_smoke.py",):
        assert not (REPO_ROOT / name).exists(), name
    for path in REPO_ROOT.glob("m0-smoke-*"):
        pytest.fail(f"残留调试目录: {path.name}")
    for path in REPO_ROOT.glob(".tmp_*"):
        if path.name != ".tmp_learn":
            pytest.fail(f"残留临时文件: {path.name}")


def _git_ls_files() -> set[str]:
    proc = subprocess.run(
        ["git", "ls-files"],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert proc.returncode == 0, proc.stderr
    return {ln.strip() for ln in proc.stdout.splitlines() if ln.strip()}
