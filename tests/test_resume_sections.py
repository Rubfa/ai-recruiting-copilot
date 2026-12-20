"""证据 v2 S1：确定性简历章节切分与 resume_taxonomy 配置项测试。

覆盖口径（plan-002 §3.1/§3.2/§3.3）：
- Markdown `#`/`##` 为章节边界，`###` 及更深保留在父章节；
- 文档标题（个人简历/Resume 等）不作为独立章节，首个章节吸收前导内容；
- 标题归一化/别名归类完全由 taxonomy YAML 单一真源驱动；
- 未匹配标题进入 fallback（category=None，label 原标题），无标题全文进 fallback「其他」；
- 空文本返回 []；所有 section 区间互斥、连续、覆盖全文且双视图偏移对齐；
- 配置 4→5：resume_taxonomy 进入 ConfigBundle / bundle_hash / SEED_ITEMS / scene1 bundle。
"""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from app.core.config import (
    CONFIG_FILES,
    ConfigError,
    load_config,
    normalize_resume_title,
    validate_resume_taxonomy,
)
from app.core.config_store import BUNDLE_SPECS, SEED_ITEMS, compute_bundle_hash, prepare_items
from app.services.resume_sections import (
    ResumeSectionError,
    load_taxonomy,
    split_resume_sections,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
CONFIG_ROOT = REPO_ROOT / "config"

pytestmark = pytest.mark.unit


SAMPLE = (
    "# 个人简历\n"
    "姓名：张三\n"
    "\n"
    "## 基本信息\n"
    "电话：138****0000\n"
    "邮箱：zhang@example.com\n"
    "\n"
    "## 教育背景\n"
    "### 某某大学\n"
    "本科 计算机科学 2018-2022\n"
    "\n"
    "## 项目经历\n"
    "### 项目一：招聘系统\n"
    "负责后端开发\n"
    "\n"
    "## 志愿经历\n"
    "社区志愿服务 2020\n"
    "\n"
    "## 其他\n"
    "自我评价：认真负责\n"
)


def _assert_coverage(text: str, sections: list[dict], redacted: str | None = None) -> None:
    cursor = 0
    for idx, section in enumerate(sections, start=1):
        assert section["section_id"] == f"sec-{idx:03d}"
        assert section["char_start"] == cursor
        assert section["char_end"] > section["char_start"]
        assert section["text"] == text[section["char_start"] : section["char_end"]]
        expected_redacted = (redacted if redacted is not None else text)[
            section["char_start"] : section["char_end"]
        ]
        assert section["text_redacted"] == expected_redacted
        cursor = section["char_end"]
    assert cursor == len(text)
    assert sum(s["char_end"] - s["char_start"] for s in sections) == len(text)


def test_split_sections_covers_text_and_maps_taxonomy() -> None:
    sections = split_resume_sections(SAMPLE)
    _assert_coverage(SAMPLE, sections)

    # 文档标题不单独成节，第一个章节吸收前言（姓名）
    assert sections[0]["category"] == "basic_info"
    assert sections[0]["source"] == "rule"
    assert sections[0]["label"] == "基本信息"
    assert sections[0]["text"].startswith("# 个人简历")
    assert "姓名：张三" in sections[0]["text"]

    by_category = {s["category"]: s for s in sections if s["category"]}
    assert set(by_category) == {"basic_info", "education", "project_experience", "self_evaluation"}
    # ### 子标题留在父章节，不成为独立 section
    assert "### 某某大学" in by_category["education"]["text"]
    assert "### 项目一：招聘系统" in by_category["project_experience"]["text"]
    # 显式「## 其他」按 taxonomy alias 归 self_evaluation
    assert by_category["self_evaluation"]["source"] == "alias"
    assert by_category["self_evaluation"]["label"] == "自我评价"
    assert "## 其他" in by_category["self_evaluation"]["text"]

    # 未匹配标题（志愿经历）独立 fallback section，原文不改写
    unmatched = [s for s in sections if s["label"] == "志愿经历"]
    assert len(unmatched) == 1
    assert unmatched[0]["category"] is None
    assert unmatched[0]["source"] == "fallback"
    assert unmatched[0]["text"].startswith("## 志愿经历")
    assert "社区志愿服务 2020" in unmatched[0]["text"]


def test_heading_aliases_english_fullwidth_numbering_and_whitespace() -> None:
    text = (
        "## Ｅｄｕｃａｔｉｏｎ\n本科\n"
        "## 2. 项目经验\n项目\n"
        "## 实习经历\n实习\n"
        "## 技 能 清 单\nPython\n"
        "## Work Experience\n公司\n"
    )
    sections = split_resume_sections(text)
    _assert_coverage(text, sections)
    cats = [s["category"] for s in sections]
    assert cats == ["education", "project_experience", "work_experience", "skills", "work_experience"]
    sources = {s["category"]: s["source"] for s in sections}
    assert sources["education"] == "rule"  # label 全角归一化后命中
    assert sources["work_experience"] == "alias"  # 实习经历 alias
    assert sources["skills"] == "alias"  # 去空白后命中 alias 技能清单
    assert next(s["label"] for s in sections if s["category"] == "skills") == "专业技能"


def test_fenced_code_lines_are_not_heading_boundaries() -> None:
    text = (
        "# 个人简历\n"
        "## 基本信息\n"
        "姓名：李四\n"
        "\n"
        "```python\n"
        "## 这不是标题\n"
        "# 也不是标题\n"
        "```\n"
        "\n"
        "## 专业技能\n"
        "Python\n"
    )
    sections = split_resume_sections(text)
    _assert_coverage(text, sections)
    assert [s["category"] for s in sections] == ["basic_info", "skills"]
    assert "## 这不是标题" in sections[0]["text"]
    assert "## 这不是标题" not in sections[1]["text"]


def test_empty_and_no_heading_fallback() -> None:
    assert split_resume_sections("") == []
    # 仅空白/纯文本无有效标题：整体进 fallback「其他」，不丢字
    text = "自由文本简历\n没有章节标题\n"
    sections = split_resume_sections(text)
    assert len(sections) == 1
    assert sections[0]["label"] == "其他"
    assert sections[0]["category"] is None
    assert sections[0]["source"] == "fallback"
    assert sections[0]["char_start"] == 0
    assert sections[0]["char_end"] == len(text)
    assert sections[0]["text"] == text
    assert sections[0]["text_redacted"] == text


def test_only_ignored_titles_becomes_single_fallback() -> None:
    text = "# 个人简历\n只有内容\n# Resume\n更多内容\n"
    sections = split_resume_sections(text)
    assert len(sections) == 1
    assert sections[0]["category"] is None
    assert sections[0]["source"] == "fallback"
    assert sections[0]["text"] == text


def test_redacted_view_alignment_and_length_mismatch() -> None:
    redacted = "".join("*" if ch.isdigit() else ch for ch in SAMPLE)
    assert len(redacted) == len(SAMPLE)
    sections = split_resume_sections(SAMPLE, redacted)
    _assert_coverage(SAMPLE, sections, redacted)
    assert all("*" in s["text_redacted"] for s in sections if s["category"] == "basic_info")

    with pytest.raises(ResumeSectionError):
        split_resume_sections(SAMPLE, redacted[:-1])
    with pytest.raises(ResumeSectionError):  # type: ignore[arg-type]
        split_resume_sections(SAMPLE, 123)  # type: ignore[arg-type]
    with pytest.raises(ResumeSectionError):  # type: ignore[arg-type]
        split_resume_sections(None)  # type: ignore[arg-type]


def test_custom_taxonomy_alias_is_single_source_of_truth() -> None:
    taxonomy = load_taxonomy(CONFIG_ROOT)
    skills = next(c for c in taxonomy["categories"] if c["id"] == "skills")
    skills["aliases"].append("独门绝技")
    validate_resume_taxonomy(taxonomy)
    text = "## 基本信息\n姓名\n## 独门绝技\n会写代码\n"
    sections = split_resume_sections(text, taxonomy=taxonomy)
    assert [s["category"] for s in sections] == ["basic_info", "skills"]
    assert sections[1]["source"] == "alias"


def test_normalize_resume_title_rules() -> None:
    taxonomy = load_taxonomy(CONFIG_ROOT)
    assert normalize_resume_title("  2. 项目经验 ## ", taxonomy) == "项目经验"
    assert normalize_resume_title("ＥＤＵＣＡＴＩＯＮ", taxonomy) == "education"
    assert normalize_resume_title("（技能清单）", taxonomy) == "技能清单"
    assert normalize_resume_title("   ", taxonomy) == ""


def test_config_four_to_five_chain() -> None:
    assert "rubrics/resume_taxonomy.yaml" in CONFIG_FILES
    bundle = load_config(CONFIG_ROOT)
    assert bundle.taxonomy["schema_version"] == "resume-taxonomy-v1"
    assert len(bundle.taxonomy["categories"]) == 9
    assert "rubrics/resume_taxonomy.yaml" in bundle.snapshot.versions
    assert len(bundle.snapshot.versions) == 5
    assert "rubrics/resume_taxonomy.yaml" in bundle.raw_sha256

    seed_keys = [logical for _, logical, _ in SEED_ITEMS]
    assert "resume_taxonomy" in seed_keys
    assert "rubric:resume_taxonomy" in BUNDLE_SPECS["scene1"]
    items, items_hash = prepare_items(CONFIG_ROOT)
    keys = [it.key for it in items]
    assert len(keys) == 5
    assert "rubric:resume_taxonomy" in keys
    assert len(items_hash) == 64
    # prepare_items 以逻辑键计算 bundle_hash；ConfigBundle.snapshot 以相对路径计算，二者各自自洽
    assert items_hash == compute_bundle_hash({it.key: it.sha256 for it in items})
    assert bundle.snapshot.bundle_hash == compute_bundle_hash(dict(bundle.raw_sha256))


def test_taxonomy_change_changes_bundle_hash_and_missing_fails_closed(tmp_path: Path) -> None:
    cfg = tmp_path / "config"
    shutil.copytree(CONFIG_ROOT, cfg)
    before = load_config(cfg)
    taxonomy_path = cfg / "rubrics" / "resume_taxonomy.yaml"
    taxonomy_path.write_text(
        taxonomy_path.read_text(encoding="utf-8") + "\n# s1-hash-probe comment\n",
        encoding="utf-8",
    )
    after = load_config(cfg)
    assert after.snapshot.bundle_hash != before.snapshot.bundle_hash
    assert (
        after.snapshot.versions["rubrics/resume_taxonomy.yaml"]
        == before.snapshot.versions["rubrics/resume_taxonomy.yaml"]
    )

    taxonomy_path.unlink()
    with pytest.raises(ConfigError):
        load_config(cfg)


def test_taxonomy_validation_negative_cases() -> None:
    base = load_taxonomy(CONFIG_ROOT)

    def fresh() -> dict:
        return load_taxonomy(CONFIG_ROOT)

    # 缺类别
    doc = fresh()
    doc["categories"] = doc["categories"][:-1]
    with pytest.raises(ConfigError):
        validate_resume_taxonomy(doc)

    # 跨类别别名冲突
    doc = fresh()
    doc["categories"][0]["aliases"].append("教育背景")
    with pytest.raises(ConfigError):
        validate_resume_taxonomy(doc)

    # 槽位字段缺失
    doc = fresh()
    doc["slot_fields"].pop("extra_sections")
    with pytest.raises(ConfigError):
        validate_resume_taxonomy(doc)

    # 标题层级重叠
    doc = fresh()
    doc["section_rules"]["subheading_levels"] = [2, 3, 4, 5, 6]
    with pytest.raises(ConfigError):
        validate_resume_taxonomy(doc)

    # ignore_titles 与业务别名冲突
    doc = fresh()
    doc["section_rules"]["ignore_titles"].append("教育背景")
    with pytest.raises(ConfigError):
        validate_resume_taxonomy(doc)

    # 空别名
    doc = fresh()
    doc["categories"][0]["aliases"].append("   ")
    with pytest.raises(ConfigError):
        validate_resume_taxonomy(doc)

    # 未知类别 id
    doc = fresh()
    doc["categories"][0]["id"] = "unknown_section"
    with pytest.raises(ConfigError):
        validate_resume_taxonomy(doc)

    # 空槽位字段声明 / 缺槽位
    doc = fresh()
    doc["slot_fields"] = {}
    with pytest.raises(ConfigError):
        validate_resume_taxonomy(doc)

    # basic_info / extra_sections 允许空证据字段枚举；其他槽位不允许为空
    doc = fresh()
    doc["slot_fields"]["basic_info"]["evidence_fields"] = []
    validate_resume_taxonomy(doc)
    doc = fresh()
    doc["slot_fields"]["education"]["evidence_fields"] = []
    with pytest.raises(ConfigError):
        validate_resume_taxonomy(doc)

    # 原样通过
    validate_resume_taxonomy(base)
