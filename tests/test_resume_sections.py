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

import json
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
from app.services.ingest import parse_file
from app.services.resume_sections import (
    ResumeSectionError,
    load_taxonomy,
    split_resume_sections,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
CONFIG_ROOT = REPO_ROOT / "config"
FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"
PARSE_KIT_FIXTURE = FIXTURES_DIR / "resume_parse_kit.json"
RESUME_009_PDF = FIXTURES_DIR / "resume-009-strong.pdf"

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

    # 顶层未知字段（拼写错误等）必须 fail-closed，不得静默忽略
    doc = fresh()
    doc["unknown_top_key"] = {"x": 1}
    with pytest.raises(ConfigError, match="未知顶层字段"):
        validate_resume_taxonomy(doc)

    # 同类别内 aliases 归一化后重复（原始字符串不同但去空白/大小写归一化相同）
    doc = fresh()
    skills = next(c for c in doc["categories"] if c["id"] == "skills")
    assert "技能清单" in skills["aliases"]
    skills["aliases"].append("技 能 清 单")
    with pytest.raises(ConfigError, match="归一化后重复"):
        validate_resume_taxonomy(doc)

    doc = fresh()
    skills = next(c for c in doc["categories"] if c["id"] == "skills")
    skills["aliases"].append("技能清单 ")  # 去空白后与已有别名相同
    with pytest.raises(ConfigError, match="归一化后重复"):
        validate_resume_taxonomy(doc)

    # 原样通过
    validate_resume_taxonomy(base)


def test_plain_text_resume_titles_are_boundaries() -> None:
    """真实 PDF/DOCX 解析结果是无 Markdown 标题的纯文本，独立标题行也必须切节。"""
    text = """个人简历
姓名：王五
求职意向
后端开发
教育背景
某大学 本科 计算机
工作/实习经历
某公司 后端开发
项目经历
某招聘系统项目
技能清单
Python、FastAPI
自我评价
认真负责
"""
    sections = split_resume_sections(text)
    _assert_coverage(text, sections)
    assert [s["category"] for s in sections] == [
        "basic_info",
        "education",
        "work_experience",
        "project_experience",
        "skills",
        "self_evaluation",
    ]
    assert [s["source"] for s in sections] == [
        "alias",
        "rule",
        "alias",
        "rule",
        "alias",
        "rule",
    ]
    assert [s["label"] for s in sections] == [
        "基本信息",
        "教育背景",
        "工作经历",
        "项目经历",
        "专业技能",
        "自我评价",
    ]
    # 「个人简历」为忽略文档标题：首节保留前言原文，不丢字
    nl = chr(10)
    assert sections[0]["text"].startswith("个人简历" + nl + "姓名：王五" + nl)
    assert "求职意向" in sections[0]["text"]
    assert sections[1]["text"].startswith("教育背景" + nl)
    assert "某公司 后端开发" in sections[2]["text"]


def test_plain_text_english_fullwidth_numbering_and_colon_titles() -> None:
    """英文标题、编号、全角编号、尾随冒号与中文空格归一化后必须命中 taxonomy。"""
    text = """RESUME
John Doe
EDUCATION
BSc Computer Science
3. 工作经历
Acme Corp
（二）项目经验：
Proj One
Work Experience
Intern
技 能 清 单：
Python
"""
    sections = split_resume_sections(text)
    _assert_coverage(text, sections)
    assert [s["category"] for s in sections] == [
        "education",
        "work_experience",
        "project_experience",
        "work_experience",
        "skills",
    ]
    nl = chr(10)
    assert sections[0]["text"].startswith("RESUME" + nl + "John Doe" + nl)
    assert "3. 工作经历" in sections[1]["text"]
    assert "（二）项目经验：" in sections[2]["text"]
    assert "技 能 清 单：" in sections[4]["text"]


def test_plain_text_body_sentences_and_prefixed_lines_not_boundaries() -> None:
    """正文句子、列表项、引用、缩进代码块里的标题词不能误切成章节边界。"""
    text = """个人简历
教育背景要求：本科及以上
具备教育背景和工作经历
负责项目经历整理
- 技能清单
> 自我评价
    工作经历
"""
    sections = split_resume_sections(text)
    _assert_coverage(text, sections)
    assert len(sections) == 1
    assert sections[0]["category"] is None
    assert sections[0]["source"] == "fallback"
    assert sections[0]["label"] == "其他"
    assert sections[0]["text"] == text


def test_bom_on_first_line_is_ignored_for_detection_with_offsets_preserved() -> None:
    """首行 BOM 不能阻断 ATX/纯文本标题识别；BOM 仍保留在首节文本与偏移中。"""
    bom = chr(0xFEFF)
    atx = bom + """## 基本信息
姓名：张三
## 教育背景
本科
"""
    sections = split_resume_sections(atx)
    _assert_coverage(atx, sections)
    assert [s["category"] for s in sections] == ["basic_info", "education"]

    plain = bom + """教育背景
本科
项目经历
项目
"""
    sections = split_resume_sections(plain)
    _assert_coverage(plain, sections)
    assert [s["category"] for s in sections] == ["education", "project_experience"]


def test_fence_info_string_does_not_close_and_fenced_plain_titles_ignored() -> None:
    """```python 带 info string 不能关闭 ``` 围栏；围栏内的 Markdown/纯文本标题均不切节。"""
    atx = """## 基本信息
姓名
```
## 技能清单
技能
```python
## 工作经历
公司
```
## 项目经历
项目
"""
    sections = split_resume_sections(atx)
    _assert_coverage(atx, sections)
    assert [s["category"] for s in sections] == ["basic_info", "project_experience"]
    assert "## 技能清单" in sections[0]["text"]
    assert "## 工作经历" in sections[0]["text"]

    plain = """教育背景
本科
```
项目经历
项目
```python
项目经历
技能
```
项目经历
项目
"""
    sections = split_resume_sections(plain)
    _assert_coverage(plain, sections)
    assert [s["category"] for s in sections] == ["education", "project_experience"]
    assert "项目经历" in sections[1]["text"]


def test_real_parse_kit_fixture_covers_plain_text_titles() -> None:
    """真实解析夹具（50 份）不依赖 data/，49 份可识别章节，仅无标题短简历合法回退。"""
    payload = json.loads(PARSE_KIT_FIXTURE.read_text(encoding="utf-8"))
    documents = payload["documents"]
    assert len(documents) == 50
    files = {d["file"] for d in documents}
    assert len(files) == 50
    assert all(name.startswith("resume-") for name in files)
    assert "resume-009-strong.pdf" in files
    assert "resume-026-edge-english.pdf" in files

    fallback_files: list[str] = []
    recognized = 0
    for doc in documents:
        text = doc["markdown"]
        redacted = doc["llm_redacted_text"]
        assert len(text) == len(redacted)
        sections = split_resume_sections(text, llm_redacted_text=redacted)
        _assert_coverage(text, sections, redacted=redacted)
        categories = [s["category"] for s in sections]
        if any(c is not None for c in categories):
            recognized += 1
        else:
            fallback_files.append(doc["file"])
    assert recognized == 49
    assert fallback_files == ["resume-007-edge-short.docx"]

    by_file = {doc["file"]: doc for doc in documents}
    strong = split_resume_sections(by_file["resume-009-strong.pdf"]["markdown"])
    assert [s["category"] for s in strong] == [
        "basic_info",
        "education",
        "work_experience",
        "project_experience",
        "skills",
        "open_source",
        "self_evaluation",
    ]
    english = split_resume_sections(by_file["resume-026-edge-english.pdf"]["markdown"])
    english_categories = {s["category"] for s in english}
    assert {"education", "work_experience", "skills"} <= english_categories
    injection = split_resume_sections(by_file["resume-046-edge-injection.pdf"]["markdown"])
    injection_categories = {s["category"] for s in injection}
    assert {
        "education",
        "work_experience",
        "project_experience",
        "self_evaluation",
    } <= injection_categories


def test_real_parse_file_end_to_end_pdf_fixture() -> None:
    """用自包含 PDF 夹具跑真实 parse_file（需 fitz），验证纯文本切分端到端可用。"""
    parsed = parse_file(RESUME_009_PDF, "doc-fixture-resume-009")
    assert parsed.markdown
    assert len(parsed.markdown) == len(parsed.llm_redacted_text)
    sections = split_resume_sections(parsed.markdown, llm_redacted_text=parsed.llm_redacted_text)
    _assert_coverage(parsed.markdown, sections, redacted=parsed.llm_redacted_text)
    assert [s["category"] for s in sections] == [
        "basic_info",
        "education",
        "work_experience",
        "project_experience",
        "skills",
        "open_source",
        "self_evaluation",
    ]
