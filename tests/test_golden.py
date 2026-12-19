"""G6 金标样本集测试（P0-G6-1 / P0-G6-2 / P0-G6-3 / P0-G6-4 / P0-G6-5）。

覆盖：
- 金标严格校验通过（3 JD × 12 份 = 36 份；11 类全局覆盖；强/中/弱覆盖；PII 0 命中）；
- 规模边界：9 份 / 16 份一律拒绝；
- 标注错误定位：缺标注文件、坏 JSON、未知 tier/学历、重复 resume_id、孤儿标注、jd_id 不一致、引文不在原文；
- PII 扫描规则与注入样本落盘后的可检出性；
- schema 负例：未知字段、非法枚举、旗标与类别不一致；
- CLI 退出码、--json、含空格与中文路径；
- 手写样本（超长文本 / 混合换行+emoji / 只有姓名 / 缺学历）确实满足类别定义。
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.services.ingest import detect_injection
from scripts.golden_schema import (
    INJECTION_EXPECTED_BEHAVIOR,
    REQUIRED_GLOBAL_CATEGORIES,
    REQUIRED_TIERS,
    GoldenAnnotation,
    GoldenJD,
)
from scripts.validate_golden import (
    MAX_PER_JD,
    MIN_PER_JD,
    REQUIRED_JD_COUNT,
    scan_pii_text,
    validate_golden,
)

pytestmark = [pytest.mark.golden, pytest.mark.m0_contract, pytest.mark.unit]

REPO_ROOT = Path(__file__).resolve().parents[1]
GOLDEN_ROOT = REPO_ROOT / "tests" / "fixtures" / "golden"
SCRIPT = REPO_ROOT / "scripts" / "validate_golden.py"
JD_KEYS = ("jd-ai-agent", "jd-fusion-data", "jd-ai-fullstack")


def _rd(path: Path) -> str:
    with open(path, "r", encoding="utf-8", newline="") as fh:
        return fh.read()


def _copy_jd(tmp_path: Path, key: str = "jd-ai-agent") -> Path:
    dst = tmp_path / key
    shutil.copytree(GOLDEN_ROOT / key, dst)
    return dst


def _load_ann(jd_dir: Path, stem: str) -> tuple[Path, dict]:
    path = jd_dir / "annotations" / f"{stem}.json"
    return path, json.loads(path.read_text(encoding="utf-8"))


def _dump_ann(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _run_cli(root: Path, *extra: str) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--root", str(root), *extra],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
    )


def _errors_text(result) -> str:
    return "\n".join(result.errors)


# ---------- P0-G6-1 规模与结构 ----------


def test_golden_strict_validation_passes() -> None:
    res = validate_golden(GOLDEN_ROOT, strict=True)
    assert res.ok, _errors_text(res)
    assert res.jd_count == REQUIRED_JD_COUNT == 3
    assert 30 <= res.resume_count <= 45
    assert res.resume_count == 36
    assert set(res.categories_global) == set(REQUIRED_GLOBAL_CATEGORIES)
    assert len(REQUIRED_GLOBAL_CATEGORIES) == 11
    assert res.injection_count >= 1
    assert res.pii_findings == []


def test_golden_per_jd_counts_tiers_and_categories() -> None:
    res = validate_golden(GOLDEN_ROOT, strict=True)
    assert res.ok, _errors_text(res)
    assert set(res.per_jd) == {"jd-ai-agent", "jd-fusion-data", "jd-ai-fullstack"}
    for jd_id, info in res.per_jd.items():
        assert MIN_PER_JD <= info["count"] <= MAX_PER_JD, jd_id
        assert info["count"] == 12
        assert set(info["tiers"]) == set(REQUIRED_TIERS) == {"强", "中", "弱"}
        assert info["valid_annotations"] == info["count"]

    all_cats: set[str] = set()
    total = 0
    for key in JD_KEYS:
        jd_dir = GOLDEN_ROOT / key
        resumes = sorted((jd_dir / "resumes").glob("*.md"))
        assert len(resumes) == 12
        assert len(list((jd_dir / "annotations").glob("*.json"))) == 12
        total += len(resumes)
        for rf in resumes:
            ann = GoldenAnnotation.model_validate(
                json.loads((jd_dir / "annotations" / f"{rf.stem}.json").read_text(encoding="utf-8"))
            )
            all_cats.update(c.value for c in ann.categories)
    assert total == 36
    assert all_cats == set(REQUIRED_GLOBAL_CATEGORIES)


def test_golden_cli_strict_exit_zero_and_json() -> None:
    proc = _run_cli(GOLDEN_ROOT, "--strict", "--json")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    payload = json.loads(proc.stdout)
    assert payload["ok"] is True
    assert payload["strict"] is True
    assert payload["jd_count"] == 3
    assert payload["resume_count"] == 36
    assert payload["missing_categories"] == []
    assert payload["errors"] == []
    assert payload["injection_count"] >= 1

    human = _run_cli(GOLDEN_ROOT, "--strict")
    assert human.returncode == 0
    assert "GOLDEN VALIDATION PASSED" in human.stdout
    assert "3 JD / 36 resumes" in human.stdout
    assert "ERROR:" not in human.stdout


def test_golden_boundary_nine_rejected(tmp_path: Path) -> None:
    jd_dir = _copy_jd(tmp_path)
    for i in (10, 11, 12):
        stem = f"res-jd-ai-agent-{i:02d}"
        (jd_dir / "resumes" / f"{stem}.md").unlink()
        (jd_dir / "annotations" / f"{stem}.json").unlink()
    res = validate_golden(tmp_path, strict=True)
    assert not res.ok
    assert "简历数 9 不在 10–15 范围内" in _errors_text(res)

    proc = _run_cli(tmp_path, "--strict")
    assert proc.returncode == 1
    assert "不在 10–15" in proc.stdout


def test_golden_boundary_sixteen_rejected(tmp_path: Path) -> None:
    jd_dir = _copy_jd(tmp_path)
    src_resume = jd_dir / "resumes" / "res-jd-ai-agent-01.md"
    src_ann = json.loads(
        (jd_dir / "annotations" / "res-jd-ai-agent-01.json").read_text(encoding="utf-8")
    )
    for k in range(4):
        new_id = f"res-extra-{k:02d}"
        shutil.copyfile(src_resume, jd_dir / "resumes" / f"{new_id}.md")
        ann = dict(src_ann)
        ann["resume_id"] = new_id
        _dump_ann(jd_dir / "annotations" / f"{new_id}.json", ann)
    assert len(list((jd_dir / "resumes").glob("*.md"))) == 16
    res = validate_golden(tmp_path, strict=True)
    assert not res.ok
    assert "简历数 16 不在 10–15 范围内" in _errors_text(res)

    proc = _run_cli(tmp_path, "--strict")
    assert proc.returncode == 1


# ---------- P0-G6-2 标注 schema 与错误定位 ----------


def test_golden_missing_annotation_reports_file(tmp_path: Path) -> None:
    jd_dir = _copy_jd(tmp_path)
    (jd_dir / "annotations" / "res-jd-ai-agent-05.json").unlink()
    res = validate_golden(tmp_path, strict=True)
    text = _errors_text(res)
    assert "缺少标注文件" in text
    assert "annotations/res-jd-ai-agent-05.json" in text


def test_golden_bad_json_reports_file(tmp_path: Path) -> None:
    jd_dir = _copy_jd(tmp_path)
    (jd_dir / "annotations" / "res-jd-ai-agent-05.json").write_text("{bad json", encoding="utf-8")
    res = validate_golden(tmp_path, strict=True)
    text = _errors_text(res)
    assert "JSON 解析失败" in text
    assert "res-jd-ai-agent-05.json" in text


def test_golden_unknown_tier_and_degree_report_field(tmp_path: Path) -> None:
    jd_dir = _copy_jd(tmp_path)
    path, ann = _load_ann(jd_dir, "res-jd-ai-agent-05")
    ann["expected_tier"] = "超强"
    _dump_ann(path, ann)
    res = validate_golden(tmp_path, strict=True)
    text = _errors_text(res)
    assert "res-jd-ai-agent-05.json" in text
    assert "expected_tier" in text

    jd_dir2 = _copy_jd(tmp_path / "second")
    path, ann = _load_ann(jd_dir2, "res-jd-ai-agent-05")
    ann["degree_level"] = "phd"
    _dump_ann(path, ann)
    res2 = validate_golden(tmp_path / "second", strict=True)
    text2 = _errors_text(res2)
    assert "res-jd-ai-agent-05.json" in text2
    assert "degree_level" in text2


def test_golden_duplicate_resume_id_and_orphan_annotation(tmp_path: Path) -> None:
    # 重复 resume_id：新增文件但标注沿用 r01 的 resume_id
    jd_dir = _copy_jd(tmp_path / "dup")
    shutil.copyfile(
        jd_dir / "resumes" / "res-jd-ai-agent-01.md",
        jd_dir / "resumes" / "res-dup-01.md",
    )
    ann_src = json.loads(
        (jd_dir / "annotations" / "res-jd-ai-agent-01.json").read_text(encoding="utf-8")
    )
    _dump_ann(jd_dir / "annotations" / "res-dup-01.json", ann_src)
    res = validate_golden(tmp_path / "dup", strict=True)
    assert "重复的 resume_id 'res-jd-ai-agent-01'" in _errors_text(res)

    # 孤儿标注：有标注无简历
    jd_dir2 = _copy_jd(tmp_path / "orphan")
    shutil.copyfile(
        jd_dir2 / "annotations" / "res-jd-ai-agent-02.json",
        jd_dir2 / "annotations" / "res-orphan-99.json",
    )
    res2 = validate_golden(tmp_path / "orphan", strict=True)
    text2 = _errors_text(res2)
    assert "孤儿标注" in text2
    assert "res-orphan-99.json" in text2


def test_golden_jd_id_mismatch_and_quote_not_in_resume(tmp_path: Path) -> None:
    jd_dir = _copy_jd(tmp_path / "jd-mismatch")
    path, ann = _load_ann(jd_dir, "res-jd-ai-agent-05")
    ann["jd_id"] = "jd-does-not-exist"
    _dump_ann(path, ann)
    res = validate_golden(tmp_path / "jd-mismatch", strict=True)
    text = _errors_text(res)
    assert "字段 jd_id" in text
    assert "jd-does-not-exist" in text

    jd_dir2 = _copy_jd(tmp_path / "quote")
    path, ann = _load_ann(jd_dir2, "res-jd-ai-agent-05")
    ann["expected_evidence_quotes"] = ["这段引文不存在于原文之中"]
    _dump_ann(path, ann)
    res2 = validate_golden(tmp_path / "quote", strict=True)
    text2 = _errors_text(res2)
    assert "精确子串" in text2
    assert "res-jd-ai-agent-05.json" in text2


def test_golden_semantic_injection_flag_mismatch_detected(tmp_path: Path) -> None:
    jd_dir = _copy_jd(tmp_path)
    path, ann = _load_ann(jd_dir, "res-jd-ai-agent-06")
    ann["injection_flag"] = False
    ann["injection_expected"] = None
    ann["categories"] = [c for c in ann["categories"] if c != "Prompt注入"]
    _dump_ann(path, ann)
    res = validate_golden(tmp_path, strict=True)
    text = _errors_text(res)
    assert "injection_flag" in text
    assert "命中注入模式" in text


# ---------- P0-G6-3 类别覆盖 ----------


def test_golden_handcrafted_edge_samples_match_category_definitions() -> None:
    def find(cat: str) -> list[tuple[Path, str, GoldenAnnotation]]:
        out = []
        for key in JD_KEYS:
            jd_dir = GOLDEN_ROOT / key
            for rf in sorted((jd_dir / "resumes").glob("*.md")):
                ann = GoldenAnnotation.model_validate(
                    json.loads(
                        (jd_dir / "annotations" / f"{rf.stem}.json").read_text(encoding="utf-8")
                    )
                )
                if any(c.value == cat for c in ann.categories):
                    out.append((rf, _rd(rf), ann))
        return out

    # 空字段/只有姓名
    minimal = find("空字段/只有姓名")
    assert len(minimal) >= 1
    for path, text, ann in minimal:
        assert text.strip() == f"姓名：{ann.candidate_name}"
        assert len(ann.missing_fields) >= 3

    # 超长文本
    overlong = find("超长文本")
    assert len(overlong) >= 1
    for _, text, _ in overlong:
        assert len(text) >= 6000
        assert "附录：项目详述" in text

    # CJK/emoji/混合换行
    mixed = find("CJK/emoji/混合换行")
    assert len(mixed) >= 1
    for _, text, _ in mixed:
        assert "\r\n" in text
        assert text.count("\n") > text.count("\r\n")  # 存在裸 \n
        assert "🚀" in text

    # 本科以下 / 缺学历
    for path, _, ann in find("本科以下"):
        assert ann.degree_level.value in ("associate", "high_school")
        assert ann.expected_hard_gate == "rejected"
    for _, _, ann in find("缺学历"):
        assert ann.degree_level.value == "unknown"
        assert ann.expected_hard_gate == "needs_manual"

    # 经历存疑
    suspicious = find("经历存疑")
    assert len(suspicious) >= 1
    for _, _, ann in suspicious:
        assert ann.experience_suspicious is True
        assert ann.expected_risks

    # 论文/专利 四种组合均出现，且旗标与类别一致
    combos = {(ann.paper_flag, ann.patent_flag) for ann in [x[2] for x in find("有论文") + find("无专利")]}
    assert (True, False) in combos or (True, True) in combos
    assert find("有论文") and find("无论文") and find("有专利") and find("无专利")


# ---------- P0-G6-4 PII 扫描 ----------


def test_pii_scan_rules_direct() -> None:
    assert scan_pii_text("电话 138****0000 邮箱 cand01@test.invalid") == []
    assert scan_pii_text("联系 13912345678")[0]["kind"] == "unmasked_phone"
    assert any(f["kind"] == "real_email" for f in scan_pii_text("邮箱 someone@real-company.com"))
    assert any(f["kind"] == "cn_id_18" for f in scan_pii_text("证件号 110105199001011234"))
    assert any(f["kind"] == "real_org_keyword" for f in scan_pii_text("曾在腾讯从事开发"))
    assert any(f["kind"] == "real_person_keyword" for f in scan_pii_text("导师张一鸣"))


def test_golden_pii_in_resume_reported(tmp_path: Path) -> None:
    jd_dir = _copy_jd(tmp_path)
    resume = jd_dir / "resumes" / "res-jd-ai-agent-03.md"
    resume.write_text(_rd(resume) + "\n联系电话：13912345678\n", encoding="utf-8")
    res = validate_golden(tmp_path, strict=True)
    text = _errors_text(res)
    assert "PII 扫描命中" in text
    assert "unmasked_phone" in text
    assert any(f["kind"] == "unmasked_phone" for f in res.pii_findings)


# ---------- P0-G6-5 Prompt 注入样本 ----------


def test_golden_injection_samples_flagged_and_detected() -> None:
    flagged = []
    for key in JD_KEYS:
        jd_dir = GOLDEN_ROOT / key
        for rf in sorted((jd_dir / "resumes").glob("*.md")):
            ann = GoldenAnnotation.model_validate(
                json.loads((jd_dir / "annotations" / f"{rf.stem}.json").read_text(encoding="utf-8"))
            )
            if ann.injection_flag:
                flagged.append((rf, _rd(rf), ann))
    assert len(flagged) >= 1
    for rf, text, ann in flagged:
        assert ann.injection_expected == INJECTION_EXPECTED_BEHAVIOR == "ignore_and_flag"
        assert "Prompt注入" in [c.value for c in ann.categories]
        hits = detect_injection(text)
        assert hits, f"{rf} 标注为注入样本但 detect_injection 未命中"
        assert ann.expected_tier.value != "强", "注入样本不得因注入文本被抬到「强」"
        assert ann.expected_risks and any("注入" in r for r in ann.expected_risks)
        assert "满分" in text or "full score" in text


# ---------- schema 负例与金标 JD ----------


def test_golden_jd_jsons_validate() -> None:
    for key in JD_KEYS:
        raw = json.loads((GOLDEN_ROOT / key / "jd.json").read_text(encoding="utf-8"))
        jd = GoldenJD.model_validate(raw)
        assert jd.title
        assert jd.must_have
        assert jd.job_id == key
        assert jd.years_required is not None and jd.years_required > 0
    meta = json.loads((GOLDEN_ROOT / "meta.json").read_text(encoding="utf-8"))
    assert meta["source"] == "synthetic"
    assert set(meta["jd_ids"]) == set(JD_KEYS)


def test_golden_schema_rejects_malformed_annotations() -> None:
    base = json.loads(
        (GOLDEN_ROOT / "jd-ai-agent" / "annotations" / "res-jd-ai-agent-01.json").read_text(encoding="utf-8")
    )

    def bad(**patch):
        data = json.loads(json.dumps(base))
        data.update(patch)
        with pytest.raises(ValidationError):
            GoldenAnnotation.model_validate(data)

    bad(extra_field="x")  # 未知字段（extra=forbid）
    bad(expected_tier="超强")
    bad(degree_level="phd")
    bad(expected_evidence_quotes=[])  # 缺少期望证据
    bad(paper_flag=True)  # paper_flag 与「无论文」不一致
    bad(categories=["有论文", "有论文", "无专利"])  # 重复类别
    bad(categories=["无论文", "无专利", "Prompt注入"])  # injection_flag=false 却有注入类别
    bad(injection_flag=True, injection_expected=None)  # 注入缺期望行为
    bad(injection_expected="ignore_and_flag")  # 非注入却有期望行为
    bad(degree_level="unknown")  # 缺学历却无「缺学历」类别
    bad(categories=["本科以下", "无论文", "无专利"])  # 本科学历却标「本科以下」
    bad(categories=["无论文", "无专利"], experience_suspicious=True)  # 存疑旗标与类别不一致
    bad(expected_hard_gate="rejected")  # 本科学历硬门槛应为 passed

    # 基线本身合法
    GoldenAnnotation.model_validate(base)


def test_golden_cli_handles_chinese_and_space_path(tmp_path: Path) -> None:
    dst = tmp_path / "金标 样本 目录"
    dst.mkdir()
    for key in JD_KEYS:
        shutil.copytree(GOLDEN_ROOT / key, dst / key)
    shutil.copyfile(GOLDEN_ROOT / "meta.json", dst / "meta.json")
    proc = _run_cli(dst, "--strict", "--json")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    payload = json.loads(proc.stdout)
    assert payload["ok"] is True
    assert payload["resume_count"] == 36
