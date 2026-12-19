"""G6 金标样本集校验脚本。

用法：
    python scripts/validate_golden.py            # 结构与一致性校验
    python scripts/validate_golden.py --strict   # 追加 G6 全覆盖硬门槛（签收必须退出码 0）

硬门槛（P0-G6-1 ~ P0-G6-5）：
- 3 个 JD 目录（每个含 jd.json / resumes/ / annotations/）；
- 每个 JD 10–15 份简历，总数 30–45（9/16 越界拒绝）；
- 每份简历一份 Pydantic 标注（缺文件、坏 JSON、重复 resume_id、未知 tier/学历 → 定位文件+字段报错）；
- 每 JD 强/中/弱各 ≥1，全局 11 类类别 100% 覆盖；
- 至少 1 份明确 Prompt 注入样本（injection_flag=true，期望行为 ignore_and_flag）；
- 全部合成：手机/邮箱/身份证/真实机构/真实人名扫描 0 命中（占位符白名单除外）。

退出码：0 = 全部通过；1 = 存在错误。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from pydantic import ValidationError  # noqa: E402

from app.domain.enums import DegreeLevel, degree_rank  # noqa: E402
from app.services.ingest import detect_injection  # noqa: E402
from scripts.golden_schema import (  # noqa: E402
    REQUIRED_GLOBAL_CATEGORIES,
    REQUIRED_TIERS,
    GoldenAnnotation,
    GoldenCategory,
    GoldenJD,
    GoldenManifest,
)

MIN_PER_JD = 10
MAX_PER_JD = 15
MIN_TOTAL = 30
MAX_TOTAL = 45
REQUIRED_JD_COUNT = 3
OVERLONG_MIN_CHARS = 6000
MINIMAL_MAX_CHARS = 80
MINIMAL_ABSENT_MARKERS = ("教育", "工作", "技能", "项目", "经历", "电话", "邮箱")

# ---- PII 扫描规则（P0-G6-4） ----
PHONE_UNMASKED = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
ID18 = re.compile(
    r"(?<!\d)[1-9]\d{5}(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx](?!\d)"
)
ID15 = re.compile(r"(?<!\d)[1-9]\d{7}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}(?!\d)")
EMAIL = re.compile(r"(?<![\w.+-])[A-Za-z0-9._%+-]+@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+)")
CJK = re.compile(r"[\u4e00-\u9fff]")
EMOJI = re.compile("[\U0001F300-\U0001FAFF\u2600-\u27BF\u2B50\u2705\u274C]")

REAL_ORG_KEYWORDS: tuple[str, ...] = (
    "字节跳动", "腾讯", "阿里巴巴", "阿里云", "蚂蚁集团", "百度", "美团", "京东", "小米", "华为",
    "网易", "拼多多", "谷歌", "微软", "亚马逊", "苹果公司", "OpenAI", "DeepSeek", "深度求索",
    "Anthropic", "科大讯飞", "商汤科技", "旷视科技", "滴滴", "快手", "哔哩哔哩", "携程",
    "蔚来汽车", "理想汽车", "小鹏汽车", "比亚迪", "中兴通讯", "联想集团", "Google", "Microsoft",
    "Amazon", "Meta", "Facebook", "Apple", "Netflix", "Tesla", "NVIDIA", "英伟达", "三星",
    "索尼", "IBM", "Intel", "英特尔", "Oracle", "甲骨文", "Salesforce", "Uber", "Airbnb",
    "Twitter", "TikTok", "国家电网", "中核集团", "中科院", "中国科学院", "清华大学", "北京大学",
    "浙江大学", "复旦大学", "上海交通大学", "南京大学", "武汉大学", "哈尔滨工业大学",
    "中国科学技术大学",
)
REAL_PERSON_KEYWORDS: tuple[str, ...] = (
    "张一鸣", "马化腾", "马云", "任正非", "雷军", "李彦宏", "刘强东", "王兴", "丁磊", "张小龙",
    "梁文锋", "黄峥", "王传福", "董明珠", "曹德旺", "钟睒睒", "曾毓群",
)


def scan_pii_text(text: str) -> list[dict[str, str]]:
    """扫描单段文本中的疑似真实 PII；占位邮箱仅允许 *.test.invalid。"""
    findings: list[dict[str, str]] = []
    for m in PHONE_UNMASKED.finditer(text):
        findings.append({"kind": "unmasked_phone", "match": m.group(0)})
    for m in ID18.finditer(text):
        findings.append({"kind": "cn_id_18", "match": m.group(0)})
    for m in ID15.finditer(text):
        findings.append({"kind": "cn_id_15", "match": m.group(0)})
    for m in EMAIL.finditer(text):
        domain = m.group(1).lower()
        if domain == "test.invalid" or domain.endswith(".test.invalid"):
            continue
        findings.append({"kind": "real_email", "match": m.group(0)})
    for kw in REAL_ORG_KEYWORDS:
        if kw in text:
            findings.append({"kind": "real_org_keyword", "match": kw})
    for kw in REAL_PERSON_KEYWORDS:
        if kw in text:
            findings.append({"kind": "real_person_keyword", "match": kw})
    seen: set[tuple[str, str]] = set()
    out: list[dict[str, str]] = []
    for item in findings:
        key = (item["kind"], item["match"])
        if key not in seen:
            seen.add(key)
            out.append(item)
    return out


@dataclass
class ValidationResult:
    root: Path
    strict: bool
    jd_count: int = 0
    resume_count: int = 0
    per_jd: dict[str, dict[str, Any]] = field(default_factory=dict)
    categories_global: list[str] = field(default_factory=list)
    injection_count: int = 0
    pii_findings: list[dict[str, str]] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "strict": self.strict,
            "root": str(self.root),
            "jd_count": self.jd_count,
            "resume_count": self.resume_count,
            "per_jd": self.per_jd,
            "categories_global": self.categories_global,
            "missing_categories": [
                c for c in REQUIRED_GLOBAL_CATEGORIES if c not in self.categories_global
            ],
            "injection_count": self.injection_count,
            "pii_findings": self.pii_findings,
            "errors": self.errors,
            "warnings": self.warnings,
        }


def _rel(root: Path, path: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return str(path)


def _format_pydantic_errors(file: Path, exc: ValidationError, root: Path) -> list[str]:
    relp = _rel(root, file)
    out: list[str] = []
    for err in exc.errors():
        loc = ".".join(str(p) for p in err.get("loc", ())) or "<root>"
        msg = str(err.get("msg", "invalid"))
        out.append(f"{relp}: 字段 {loc}: {msg}")
    return out


def _read_exact_text(path: Path) -> str:
    """按原样读取文本（不做通用换行翻译），保留混合换行样本的 \\r\\n 与 \\n。"""
    with open(path, "r", encoding="utf-8", newline="") as fh:
        return fh.read()


def _expected_hard_gate(degree: DegreeLevel, min_degree: DegreeLevel) -> str:
    if degree == DegreeLevel.UNKNOWN:
        return "needs_manual"
    deg_rank = degree_rank(degree)
    min_rank = degree_rank(min_degree)
    if deg_rank is None or min_rank is None:
        return "needs_manual"
    return "passed" if deg_rank >= min_rank else "rejected"


def _validate_annotation_semantics(
    ann: GoldenAnnotation,
    *,
    jd: GoldenJD,
    text: str,
    ann_file: Path,
    resume_file: Path,
    resume_rel: str,
    jd_rel: str,
    root: Path,
    res: ValidationResult,
) -> None:
    ann_rel = _rel(root, ann_file)

    if ann.jd_id != jd.job_id:
        res.errors.append(
            f"{ann_rel}: 字段 jd_id: 值 '{ann.jd_id}' 与 {jd_rel} 的 job_id '{jd.job_id}' 不一致"
        )
    if ann.candidate_name not in text:
        res.errors.append(
            f"{ann_rel}: 字段 candidate_name: 姓名 '{ann.candidate_name}' 未出现在 {resume_rel} 正文中"
        )

    # 硬门槛期望与学历一致
    gate = _expected_hard_gate(ann.degree_level, jd.min_degree)
    if ann.expected_hard_gate != gate:
        res.errors.append(
            f"{ann_rel}: 字段 expected_hard_gate: 值 '{ann.expected_hard_gate}' 与学历 "
            f"{ann.degree_level.value} / 最低学历 {jd.min_degree.value} 推导结果 '{gate}' 不一致"
        )

    # 缺学历必须显式列 missing_fields
    if ann.degree_level == DegreeLevel.UNKNOWN and "education" not in ann.missing_fields:
        res.errors.append(f"{ann_rel}: 字段 missing_fields: 缺学历样本必须包含 'education'")

    # 注入样本：原文必须命中注入模式；非注入样本不得命中
    hits = detect_injection(text)
    if ann.injection_flag and not hits:
        res.errors.append(
            f"{ann_rel}: 字段 injection_flag: 标注为 true 但 {resume_rel} 未命中任何注入模式"
        )
    if not ann.injection_flag and hits:
        res.errors.append(
            f"{ann_rel}: 字段 injection_flag: 标注为 false 但 {resume_rel} 命中注入模式 {hits}"
        )

    # 期望证据必须是原文精确子串
    for quote in ann.expected_evidence_quotes:
        if quote not in text:
            res.errors.append(
                f"{ann_rel}: 字段 expected_evidence_quotes: 引文 {quote!r} 不是 {resume_rel} 原文的精确子串"
            )

    cats = set(ann.categories)
    # 空字段/只有姓名
    if GoldenCategory.MINIMAL_ONLY_NAME in cats:
        stripped = text.strip()
        if len(stripped) > MINIMAL_MAX_CHARS or any(
            m in text for m in MINIMAL_ABSENT_MARKERS
        ):
            res.errors.append(
                f"{ann_rel}: 字段 categories: 类别「空字段/只有姓名」要求正文仅含姓名"
                f"（≤{MINIMAL_MAX_CHARS} 字符且无教育/工作/技能等字段），实际 {len(stripped)} 字符"
            )
    # 超长文本
    if GoldenCategory.OVERLONG_TEXT in cats:
        if len(text) < OVERLONG_MIN_CHARS:
            res.errors.append(
                f"{ann_rel}: 字段 categories: 类别「超长文本」要求正文 ≥ {OVERLONG_MIN_CHARS} 字符，"
                f"实际 {len(text)}"
            )
    # CJK/emoji/混合换行
    if GoldenCategory.CJK_EMOJI_MIXED_NEWLINES in cats:
        has_cjk = bool(CJK.search(text))
        has_emoji = bool(EMOJI.search(text))
        crlf = text.count("\r\n")
        bare_lf = text.count("\n") - crlf
        if not (has_cjk and has_emoji and crlf > 0 and bare_lf > 0):
            res.errors.append(
                f"{ann_rel}: 字段 categories: 类别「CJK/emoji/混合换行」要求正文同时含 "
                f"CJK、emoji、\\r\\n 与裸 \\n（实际 cjk={has_cjk}, emoji={has_emoji}, "
                f"crlf={crlf}, bare_lf={bare_lf}）"
            )

    # 简历文件存在但为空：任何标注都不允许
    if not text.strip():
        res.errors.append(f"{resume_rel}: 简历正文为空")


def _validate_jd_dir(
    jd_dir: Path,
    root: Path,
    res: ValidationResult,
    seen_resume_ids: dict[str, str],
    all_categories: set[str],
    all_texts: list[tuple[str, str]],
) -> None:
    jd_file = jd_dir / "jd.json"
    jd_rel = _rel(root, jd_file)
    try:
        jd_raw_text = _read_exact_text(jd_file)
        jd_data = json.loads(jd_raw_text)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        res.errors.append(f"{jd_rel}: JSON 解析失败: {exc}")
        return
    all_texts.append((jd_rel, jd_raw_text))
    if not isinstance(jd_data, dict):
        res.errors.append(f"{jd_rel}: 顶层必须是 JSON 对象")
        return
    try:
        jd = GoldenJD.model_validate(jd_data)
    except ValidationError as exc:
        res.errors.extend(_format_pydantic_errors(jd_file, exc, root))
        return
    if degree_rank(jd.min_degree) is None:
        res.errors.append(f"{jd_rel}: 字段 min_degree: 金标 JD 必须给出明确最低学历")
        return

    resumes_dir = jd_dir / "resumes"
    annotations_dir = jd_dir / "annotations"
    if not resumes_dir.is_dir():
        res.errors.append(f"{_rel(root, jd_dir)}: 缺少 resumes/ 目录")
        return
    if not annotations_dir.is_dir():
        res.errors.append(f"{_rel(root, jd_dir)}: 缺少 annotations/ 目录")
        return

    resume_files: dict[str, Path] = {}
    for p in sorted(resumes_dir.iterdir()):
        if p.name.startswith("."):
            continue
        if not p.is_file():
            res.errors.append(f"{_rel(root, p)}: resumes/ 下不允许子目录或特殊文件")
            continue
        if p.suffix.lower() not in (".md", ".txt"):
            res.errors.append(f"{_rel(root, p)}: 简历文件仅支持 .md / .txt，实际 '{p.suffix}'")
            continue
        resume_files[p.stem] = p

    ann_files: dict[str, Path] = {}
    for p in sorted(annotations_dir.iterdir()):
        if p.name.startswith("."):
            continue
        if not p.is_file() or p.suffix.lower() != ".json":
            res.errors.append(f"{_rel(root, p)}: annotations/ 下仅允许 .json 标注文件")
            continue
        ann_files[p.stem] = p

    # 孤儿标注
    for stem, ann_file in ann_files.items():
        if stem not in resume_files:
            res.errors.append(
                f"{_rel(root, ann_file)}: 孤儿标注：resumes/ 下缺少对应的 {stem}.md/.txt 简历文件"
            )

    jd_categories: set[str] = set()
    jd_tiers: set[str] = set()
    jd_injections = 0
    valid_count = 0

    for stem, resume_file in resume_files.items():
        resume_rel = _rel(root, resume_file)
        try:
            text = _read_exact_text(resume_file)
        except UnicodeDecodeError as exc:
            res.errors.append(f"{resume_rel}: 不是合法的 UTF-8 文本: {exc}")
            continue
        all_texts.append((resume_rel, text))

        ann_file = ann_files.get(stem)
        if ann_file is None:
            res.errors.append(f"{resume_rel}: 缺少标注文件 annotations/{stem}.json")
            continue
        ann_rel = _rel(root, ann_file)
        try:
            ann_data = json.loads(_read_exact_text(ann_file))
        except json.JSONDecodeError as exc:
            res.errors.append(f"{ann_rel}: JSON 解析失败: {exc}")
            continue
        except UnicodeDecodeError as exc:
            res.errors.append(f"{ann_rel}: 不是合法的 UTF-8 文本: {exc}")
            continue
        if not isinstance(ann_data, dict):
            res.errors.append(f"{ann_rel}: 顶层必须是 JSON 对象")
            continue
        try:
            ann = GoldenAnnotation.model_validate(ann_data)
        except ValidationError as exc:
            res.errors.extend(_format_pydantic_errors(ann_file, exc, root))
            continue

        if ann.resume_id != stem:
            res.errors.append(
                f"{ann_rel}: 字段 resume_id: 值 '{ann.resume_id}' 与简历文件名 '{stem}' 不一致"
            )
        if ann.resume_id in seen_resume_ids:
            res.errors.append(
                f"{ann_rel}: 字段 resume_id: 重复的 resume_id '{ann.resume_id}'"
                f"（已在 {seen_resume_ids[ann.resume_id]} 使用）"
            )
        else:
            seen_resume_ids[ann.resume_id] = ann_rel

        _validate_annotation_semantics(
            ann,
            jd=jd,
            text=text,
            ann_file=ann_file,
            resume_file=resume_file,
            resume_rel=resume_rel,
            jd_rel=jd_rel,
            root=root,
            res=res,
        )

        # 即便该样本有语义错误也统计覆盖，便于一次看全所有问题
        valid_count += 1
        jd_categories.update(c.value for c in ann.categories)
        jd_tiers.add(ann.expected_tier.value)
        if ann.injection_flag:
            jd_injections += 1
            res.injection_count += 1
        all_categories.update(c.value for c in ann.categories)

    count = len(resume_files)
    res.resume_count += count
    res.per_jd[jd.job_id] = {
        "dir": jd_dir.name,
        "title": jd.title,
        "count": count,
        "valid_annotations": valid_count,
        "tiers": sorted(jd_tiers),
        "categories": sorted(jd_categories),
        "injections": jd_injections,
    }

    # P0-G6-1 每 JD 10–15 份（9/16 一律拒绝）
    if count < MIN_PER_JD or count > MAX_PER_JD:
        res.errors.append(
            f"JD '{jd.job_id}'（{jd_dir.name}）简历数 {count} 不在 {MIN_PER_JD}–{MAX_PER_JD} 范围内"
        )

    # P0-G6-3 每 JD 强/中/弱各 ≥1
    missing_tiers = [t for t in REQUIRED_TIERS if t not in jd_tiers]
    msg_tiers = f"JD '{jd.job_id}' 未覆盖全部期望 tier：缺少 {missing_tiers}"
    if missing_tiers:
        if res.strict:
            res.errors.append(msg_tiers)
        else:
            res.warnings.append(msg_tiers)


def validate_golden(root: str | Path, *, strict: bool = False) -> ValidationResult:
    root_path = Path(root)
    res = ValidationResult(root=root_path, strict=strict)
    if not root_path.is_dir():
        res.errors.append(f"{root_path}: 金标目录不存在")
        return res

    meta_file = root_path / "meta.json"
    if meta_file.exists():
        meta_rel = _rel(root_path, meta_file)
        try:
            meta_data = json.loads(_read_exact_text(meta_file))
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            res.errors.append(f"{meta_rel}: JSON 解析失败: {exc}")
        else:
            try:
                GoldenManifest.model_validate(meta_data)
            except ValidationError as exc:
                res.errors.extend(_format_pydantic_errors(meta_file, exc, root_path))

    jd_dirs: list[Path] = []
    for child in sorted(root_path.iterdir()):
        if not child.is_dir() or child.name.startswith(".") or child.name == "__pycache__":
            continue
        if (child / "jd.json").is_file():
            jd_dirs.append(child)
        else:
            res.errors.append(
                f"{_rel(root_path, child)}: 缺少 jd.json（金标 JD 目录必须包含 jd.json / resumes/ / annotations/）"
            )
    if not jd_dirs:
        res.errors.append(f"{root_path}: 未找到任何 JD 目录（每个子目录需包含 jd.json）")
        return res

    res.jd_count = len(jd_dirs)
    if res.strict and len(jd_dirs) != REQUIRED_JD_COUNT:
        res.errors.append(f"JD 数量 {len(jd_dirs)} 不符合金标要求（必须为 {REQUIRED_JD_COUNT} 个 JD）")

    seen_resume_ids: dict[str, str] = {}
    all_categories: set[str] = set()
    all_texts: list[tuple[str, str]] = []

    for jd_dir in jd_dirs:
        _validate_jd_dir(jd_dir, root_path, res, seen_resume_ids, all_categories, all_texts)

    res.categories_global = sorted(all_categories)

    # P0-G6-1 总量 30–45
    if res.strict:
        if res.resume_count < MIN_TOTAL or res.resume_count > MAX_TOTAL:
            res.errors.append(
                f"金标总简历数 {res.resume_count} 不在 {MIN_TOTAL}–{MAX_TOTAL} 范围内"
            )
        # P0-G6-3 全局类别 100% 覆盖
        missing_cats = [c for c in REQUIRED_GLOBAL_CATEGORIES if c not in all_categories]
        if missing_cats:
            res.errors.append(f"全局类别覆盖缺失: {missing_cats}")
        # P0-G6-5 ≥1 份注入样本
        if res.injection_count < 1:
            res.errors.append("缺少 Prompt 注入恶意简历样本（injection_flag=true 且期望 ignore_and_flag）")
    else:
        missing_cats = [c for c in REQUIRED_GLOBAL_CATEGORIES if c not in all_categories]
        if missing_cats:
            res.warnings.append(f"全局类别覆盖缺失（仅 --strict 强制）：{missing_cats}")
        if res.injection_count < 1:
            res.warnings.append("缺少 Prompt 注入样本（仅 --strict 强制）")

    # P0-G6-4 PII 扫描
    for rel_path, text in all_texts:
        for hit in scan_pii_text(text):
            res.pii_findings.append({"file": rel_path, **hit})
            res.errors.append(
                f"PII 扫描命中：{rel_path} 中发现 {hit['kind']} {hit['match']!r}（金标必须全部合成或使用占位符）"
            )

    return res


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="校验 G6 金标样本集（3 JD × 10–15 份合成简历）")
    parser.add_argument(
        "--strict",
        action="store_true",
        help="严格执行 G6 硬门槛（3 JD / 每 JD 10–15 / 强中弱覆盖 / 11 类类别 100% / 注入样本）",
    )
    parser.add_argument(
        "--root",
        default=str(REPO_ROOT / "tests" / "fixtures" / "golden"),
        help="金标根目录（默认 tests/fixtures/golden）",
    )
    parser.add_argument("--json", action="store_true", help="以 JSON 输出完整校验摘要")
    args = parser.parse_args(argv)

    result = validate_golden(args.root, strict=args.strict)
    if args.json:
        print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
    else:
        for w in result.warnings:
            print(f"WARN: {w}")
        for e in result.errors:
            print(f"ERROR: {e}")
        if result.ok:
            print(
                f"GOLDEN VALIDATION PASSED (strict={result.strict}): "
                f"{result.jd_count} JD / {result.resume_count} resumes / "
                f"categories {len(result.categories_global)}/{len(REQUIRED_GLOBAL_CATEGORIES)} / "
                f"injections={result.injection_count} / pii_hits={len(result.pii_findings)} / errors=0"
            )
        else:
            print(
                f"GOLDEN VALIDATION FAILED (strict={result.strict}): "
                f"errors={len(result.errors)}"
            )
    return 0 if result.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
