"""Mock LLM 的确定性"判断与生成"逻辑（只替代 LLM，不替代任何确定性校验）。

设计约束（R-08）：
- 不预置任何"简历 ID -> 结果"的映射表；所有输出只依赖当次 input_data
  （job、llm_redacted_text/parsed_text、profile、rubric、required_gaps、evidence_ids 等）。
- 所有 quote 只能从当次文本（优先 llm_redacted_text 脱敏视图，缺省回退 parsed_text）的现有行中截取
  （负例标记除外，用于验证回验/降级链路真实生效）。
- 输出 JSON 形态与真实 LLM 约定一致：未经验证的原始判断（raw）。
"""
from __future__ import annotations

import re
from typing import Any

MOCK_MARKERS: tuple[str, ...] = (
    "MOCK_NEG_QUOTE_CORE",
    "MOCK_NEG_QUOTE_OPTIONAL",
    "MOCK_NEG_REFLECT",
    "MOCK_NEG_QUESTIONS_FIXABLE",
    "MOCK_NEG_QUESTIONS_UNQUALIFIED",
    "MOCK_NEG_NO_DEGREE",
)

FABRICATED_CORE_QUOTE = "主导量子推荐引擎重构，转化率提升 500%，服务 10 亿用户"
FABRICATED_OPTIONAL_QUOTE = "以第一作者发表 Nature 论文两篇，拥有三项授权发明专利"

SKILL_LEXICON: tuple[str, ...] = (
    "Python", "Java", "Go", "C++", "JavaScript", "TypeScript", "SQL", "Redis", "MySQL",
    "PostgreSQL", "MongoDB", "Kafka", "RabbitMQ", "Docker", "Kubernetes", "K8s",
    "LangChain", "LangGraph", "RAG", "PyTorch", "TensorFlow", "FastAPI", "Flask",
    "Django", "Vue", "React", "Spring", "Node.js", "Spark", "Hadoop", "Hive", "Flink",
    "Elasticsearch", "Milvus", "Linux", "Git", "AWS", "微服务", "分布式", "高并发",
    "高可用", "LLM", "大模型", "Agent", "Prompt", "向量数据库", "知识图谱", "风控",
    "推荐系统", "搜索", "NLP", "CV", "机器学习", "深度学习", "数据仓库", "数据治理",
    "架构设计", "性能优化", "中台", "SaaS", "ToB", "SQLite", "CI/CD", "Jenkins",
)

SOFT_LEXICON: tuple[str, ...] = ("沟通", "协作", "团队", "推动", "自驱", "学习能力", "owner", "责任心")

DEGREE_KEYWORDS: tuple[tuple[str, str], ...] = (
    ("博士", "doctorate"),
    ("硕士", "master"),
    ("研究生", "master"),
    ("本科", "bachelor"),
    ("学士", "bachelor"),
    ("大专", "associate"),
    ("专科", "associate"),
    ("高中", "high_school"),
)

MAJOR_LEXICON: tuple[str, ...] = (
    "计算机科学与技术", "软件工程", "计算机", "人工智能", "数据科学与大数据技术", "数据科学",
    "电子信息", "通信工程", "自动化", "数学", "统计学", "信息管理与信息系统", "信息管理",
    "网络工程", "信息安全", "机械工程", "物理学", "金融学", "市场营销", "汉语言文学",
)

TECH_MAJOR_HINTS: tuple[str, ...] = (
    "计算机", "软件", "人工智能", "数据", "电子", "通信", "自动化", "信息", "数学", "统计", "网络", "智能",
)

DIM_KEYWORDS: dict[str, tuple[str, ...]] = {
    "d02": ("架构", "高并发", "高可用", "性能优化", "性能", "源码", "压测", "调优", "容灾", "重构", "独立负责"),
    "d06": ("负责", "主导", "跨团队", "跨部门", "协作", "带领", "管理", "owner", "对接", "统筹", "牵头"),
    "d11": ("晋升", "成长", "转型", "跨界", "自学", "负责人", "提升", "突破", "进阶", "从", "到"),
}

DIM_KEYWORD_REGEX: dict[str, re.Pattern[str]] = {
    "d11": re.compile(r"晋升|成长|转型|跨界|自学|负责人|提升|突破|进阶|从.+到|骨干|晋升为"),
}

QUANT_RE = re.compile(r"\d+(?:\.\d+)?\s*(?:%|％|倍|万|亿|ms|qps|tps|人|次|小时|天|项|版|套|条|个)", re.IGNORECASE)
YEARS_RE = re.compile(
    r"(\d+(?:\.\d+)?)\s*年(?:以上)?(?:的)?(?:工作|开发|研发|从业|相关)?经验|(\d+)\+?\s*years?(?:\s+of)?(?:\s+experience)?",
    re.IGNORECASE,
)
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
PHONE_RE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")

CERT_KEYWORDS = ("证书", "认证", "CKA", "PMP", "软考", "CPA", "AWS Certified", "雅思", "托福")
PUB_KEYWORDS = ("论文", "发表", "SCI", "EI", "paper", "Paper", "顶会", "期刊")
PATENT_KEYWORDS = ("专利", "patent", "Patent")
OPEN_SOURCE_KEYWORDS = ("开源", "GitHub", "github", "open source", "Open Source")

QUESTION_ANGLES: tuple[str, ...] = (
    "核心原理与关键取舍",
    "落地场景与边界条件",
    "性能与稳定性保障",
    "跨角色协作与推进",
    "问题排查与复盘改进",
    "备选方案对比与选型",
    "风险识别与回滚预案",
    "效果度量与结果归因",
    "技术演进与后续规划",
    "最复杂问题的拆解过程",
)

QUESTION_CATEGORIES: tuple[str, ...] = ("技术深挖", "项目经历", "场景设计", "行为面", "动机与稳定性")


# --------------------------------------------------------------------------- #
# 公共辅助
# --------------------------------------------------------------------------- #
def find_mock_markers(text: str) -> list[str]:
    return [m for m in MOCK_MARKERS if m in (text or "")]


def _lines(text: str) -> list[str]:
    return [ln.strip() for ln in (text or "").splitlines() if ln.strip()]


def _contains_ascii_word(line_lower: str, term: str) -> bool:
    t = term.lower()
    if t.isascii():
        # 对 ASCII 词做边界匹配，避免 Go 命中 Google、RAG 命中 storage
        pattern = r"(?<![a-z0-9_+#])" + re.escape(t) + r"(?![a-z0-9_+#])"
        return re.search(pattern, line_lower) is not None
    return t in line_lower


def _line_has_term(line: str, term: str) -> bool:
    return _contains_ascii_word(line.lower(), term)


def _first_line(lines: list[str], predicate) -> str:  # noqa: ANN001
    for ln in lines:
        if predicate(ln):
            return ln
    return ""


def _fallback_first(lines: list[str]) -> str:
    return lines[0] if lines else ""


# --------------------------------------------------------------------------- #
# 1) 简历画像抽取（模拟 LLM 结构化输出；quote 为当次文本原行）
# --------------------------------------------------------------------------- #
def _doc_text(inp: dict[str, Any]) -> str:
    """取 LLM 应看到的简历文本：优先脱敏视图 llm_redacted_text，缺省回退 parsed_text。"""
    redacted = inp.get("llm_redacted_text")
    if isinstance(redacted, str) and redacted:
        return redacted
    return str(inp.get("parsed_text") or "")


def _extract_profile(inp: dict[str, Any]) -> dict[str, Any]:
    text = _doc_text(inp)
    lines = _lines(text)
    markers = find_mock_markers(text)

    name = "候选人"
    section_headers = ("教育背景", "工作经历", "项目经历", "技能", "专业技能", "自我评价", "求职意向", "基本信息")
    for ln in lines[:4]:
        cleaned = ln.lstrip("#").strip()
        if not cleaned or len(cleaned) > 24 or "简历" in cleaned or "Resume" in cleaned:
            continue
        # 到正文分节标题即停止：说明前面的姓名区域已被掩码或缺失，不再把后续内容误当姓名
        if cleaned in section_headers:
            break
        # 跳过联系方式/受保护字段等标签行，以及被脱敏掩码过的姓名行，避免把掩码当姓名
        if any(tag in cleaned for tag in ("电话", "邮箱", "手机", "Email", "email", "Phone", "@", "*")):
            continue
        if EMAIL_RE.search(cleaned) or PHONE_RE.search(cleaned):
            continue
        name = cleaned
        break

    contact_parts: list[str] = []
    m_email = EMAIL_RE.search(text)
    if m_email:
        contact_parts.append(m_email.group(0))
    m_phone = PHONE_RE.search(text)
    if m_phone:
        contact_parts.append(m_phone.group(0))

    # 学历：取最高学历关键字所在行
    degree_level = "unknown"
    degree_quote = ""
    if "MOCK_NEG_NO_DEGREE" not in markers:
        for kw, level in DEGREE_KEYWORDS:
            q = _first_line(lines, lambda ln, kw=kw: kw in ln)
            if q:
                degree_level = level
                degree_quote = q
                break

    major = ""
    major_quote = ""
    for mj in sorted(MAJOR_LEXICON, key=len, reverse=True):
        q = _first_line(lines, lambda ln, mj=mj: mj in ln)
        if q:
            major = mj
            major_quote = q
            break

    years: float | None = None
    years_quote = ""
    m_year = YEARS_RE.search(text)
    if m_year:
        raw_num = m_year.group(1) or m_year.group(2)
        try:
            years = float(raw_num)
        except (TypeError, ValueError):
            years = None
        years_quote = _first_line(lines, lambda ln: m_year.group(0) in ln)
    elif "应届" in text:
        years = 0.0
        years_quote = _first_line(lines, lambda ln: "应届" in ln)

    hard: list[str] = []
    for term in SKILL_LEXICON:
        if _first_line(lines, lambda ln, term=term: _line_has_term(ln, term)):
            hard.append(term)
    soft = [t for t in SOFT_LEXICON if t in text]

    skills_quote = ""
    if hard:
        best_line, best_hits = "", 0
        for ln in lines:
            hits = sum(1 for term in hard if _line_has_term(ln, term))
            if hits > best_hits:
                best_line, best_hits = ln, hits
        skills_quote = best_line

    def _pick_lines(keywords: tuple[str, ...], limit: int = 3) -> list[str]:
        out: list[str] = []
        for ln in lines:
            if any(k in ln for k in keywords) and ln not in out:
                out.append(ln)
            if len(out) >= limit:
                break
        return out

    return {
        "name": name,
        "contact": " ".join(contact_parts),
        "summary": "",
        "degree_level": degree_level,
        "degree_quote": degree_quote,
        "major": major,
        "major_quote": major_quote,
        "years_of_experience": years,
        "years_quote": years_quote,
        "skills": {"hard": hard, "soft": soft},
        "skills_quote": skills_quote,
        "certificates": _pick_lines(CERT_KEYWORDS, 2),
        "publications": _pick_lines(PUB_KEYWORDS, 2),
        "patents": _pick_lines(PATENT_KEYWORDS, 2),
        "open_source": _pick_lines(OPEN_SOURCE_KEYWORDS, 2),
    }


# --------------------------------------------------------------------------- #
# 2) 11 维初评 / 引用修复（同源确定性启发式，只看当次输入）
# --------------------------------------------------------------------------- #
def _score_dimensions(inp: dict[str, Any]) -> list[dict[str, Any]]:
    job = inp.get("job") or {}
    text = _doc_text(inp)
    profile = inp.get("profile") or {}
    rubric_dims: list[dict[str, Any]] = list(inp.get("rubric_dims") or inp.get("dimensions") or [])
    lines = _lines(text)
    markers = find_mock_markers(text)
    first = _fallback_first(lines)
    profile_skills = list((profile.get("skills") or {}).get("hard") or [])

    must_have = [str(x) for x in (job.get("must_have") or []) if str(x).strip()]
    nice = [str(x) for x in (job.get("nice_to_have") or []) if str(x).strip()]
    domain = str(job.get("domain") or "").strip()
    job_family = str(job.get("job_family") or "").strip()
    title = str(job.get("title") or "").strip()
    years_required = job.get("years_required")
    major = str(profile.get("major") or "").strip()
    major_quote = next(
        (ln for ln in lines if major and major in ln), ""
    )
    years_quote = _first_line(lines, lambda ln: bool(YEARS_RE.search(ln))) or _first_line(
        lines, lambda ln: "应届" in ln
    )

    def dim_out(dim_id: str, name: str, score: float | None, quote: str, gap: str, status: str, conf: float) -> dict[str, Any]:
        return {
            "id": dim_id,
            "score": score,
            "quote": quote,
            "gap": gap,
            "confidence": conf,
            "status": status,
        }

    def scored(dim_id: str, score: float, quote: str, conf: float = 0.75) -> dict[str, Any]:
        name = _dim_name(rubric_dims, dim_id)
        s = round(float(score), 1)
        gap = f"{name}证据不足（{s}分）：建议面试重点核验" if s < 6 else ""
        return dim_out(dim_id, name, s, quote, gap, "scored", conf)

    def insufficient(dim_id: str, conf: float = 0.3) -> dict[str, Any]:
        name = _dim_name(rubric_dims, dim_id)
        return dim_out(dim_id, name, None, "", f"{name}缺少可回验证据", "insufficient_evidence", conf)

    def optional_missing(dim_id: str) -> dict[str, Any]:
        name = _dim_name(rubric_dims, dim_id)
        return dim_out(dim_id, name, 0.0, "", "", "optional_missing", 0.9)

    results: dict[str, dict[str, Any]] = {}
    all_names = {d.get("id"): d.get("name", "") for d in rubric_dims} if rubric_dims else {}

    def _dim_name(dims: list[dict[str, Any]], dim_id: str) -> str:
        for d in dims:
            if d.get("id") == dim_id:
                return str(d.get("name") or dim_id)
        return all_names.get(dim_id) or dim_id

    # d01 核心技能匹配：must_have 在文本/画像中的覆盖
    mh_terms = must_have or nice or profile_skills
    matched = [t for t in mh_terms if _first_line(lines, lambda ln, t=t: _line_has_term(ln, t))]
    if not lines:
        results["d01"] = insufficient("d01")
    elif not mh_terms:
        results["d01"] = insufficient("d01")
    else:
        ratio = len(matched) / len(mh_terms)
        q = ""
        for t in matched:
            q = _first_line(lines, lambda ln, t=t: _line_has_term(ln, t))
            if q:
                break
        if not q:
            q = _first_line(lines, lambda ln: any(_line_has_term(ln, t) for t in profile_skills)) or first
        results["d01"] = scored("d01", 3 + 6 * ratio, q, conf=0.8 if matched else 0.6)

    # d02 技能深度
    depth_kw = DIM_KEYWORDS["d02"]
    depth_lines = [ln for ln in lines if any(k in ln for k in depth_kw)]
    q = depth_lines[0] if depth_lines else first
    results["d02"] = scored("d02", 5 + min(4, len(depth_lines)), q, 0.8 if depth_lines else 0.55)

    # d03 项目相关度
    project_lines = [ln for ln in lines if "项目" in ln]
    domain_terms = [domain] if domain else []
    if not domain_terms and job_family:
        domain_terms = [job_family]
    domain_hits = [ln for ln in lines if any(t and t in ln for t in domain_terms)]
    score03 = 5 if project_lines else 3
    score03 += min(4, 2 * len(domain_hits)) if project_lines else 0
    q03 = project_lines[0] if project_lines else first
    if "MOCK_NEG_QUOTE_CORE" in markers:
        # 负例：伪造引用（原文不存在）→ 由 evidence_verify + repair 真实拦截
        results["d03"] = dim_out("d03", "项目相关度", 7.0, FABRICATED_CORE_QUOTE, "", "scored", 0.9)
    else:
        results["d03"] = scored("d03", min(9, score03), q03, 0.75 if project_lines else 0.5)

    # d04 项目成果与量化影响
    quant_lines = [ln for ln in lines if QUANT_RE.search(ln)]
    q04 = quant_lines[0] if quant_lines else first
    results["d04"] = scored("d04", 3 + min(6, 2 * len(quant_lines)), q04, 0.85 if quant_lines else 0.5)

    # d05 年限与职级匹配
    yrs = profile.get("years_of_experience")
    try:
        req = float(years_required) if years_required is not None else None
    except (TypeError, ValueError):
        req = None
    if req is None:
        score05 = 6.0
    elif yrs is None:
        score05 = 4.0
    else:
        try:
            y = float(yrs)
        except (TypeError, ValueError):
            y = 0.0
        if y >= req:
            score05 = 8.0
        elif y >= req - 1:
            score05 = 6.0
        else:
            score05 = 4.0
    q05 = years_quote or _first_line(lines, lambda ln: "工作经历" in ln or "项目经历" in ln) or first
    results["d05"] = scored("d05", score05, q05, 0.7)

    # d06 职责范围与协作复杂度
    scope_kw = DIM_KEYWORDS["d06"]
    scope_lines = [ln for ln in lines if any(k in ln.lower() or k in ln for k in scope_kw)]
    q06 = scope_lines[0] if scope_lines else first
    results["d06"] = scored("d06", 4 + min(5, 1.5 * len(scope_lines)), q06, 0.8 if scope_lines else 0.5)

    # d07 领域/行业背景
    if domain_terms:
        d_hits = [ln for ln in lines if any(t in ln for t in domain_terms)]
        q07 = d_hits[0] if d_hits else first
        results["d07"] = scored("d07", 3 + min(6, 2 * len(d_hits)), q07, 0.8 if d_hits else 0.5)
    else:
        results["d07"] = scored("d07", 5.0, first, 0.5)

    # d08 论文/专利/开源（可选成果维）
    pub_lines = [
        ln for ln in lines
        if any(k in ln for k in PUB_KEYWORDS) or any(k in ln for k in PATENT_KEYWORDS) or any(k in ln for k in OPEN_SOURCE_KEYWORDS)
    ]
    if "MOCK_NEG_QUOTE_OPTIONAL" in markers:
        results["d08"] = dim_out("d08", "论文/专利/开源与公开成果", 7.5, FABRICATED_OPTIONAL_QUOTE, "", "scored", 0.9)
    elif pub_lines:
        results["d08"] = scored("d08", min(9, 5 + 2 * len(pub_lines)), pub_lines[0], 0.85)
    else:
        results["d08"] = optional_missing("d08")

    # d09 专业资质/技术认证（可选）
    cert_lines = [
        ln for ln in lines
        if any(k in ln for k in CERT_KEYWORDS) and not any(k in ln for k in ("学位证书", "毕业证书", "学历证书"))
    ]
    if cert_lines:
        results["d09"] = scored("d09", 7.0, cert_lines[0], 0.85)
    else:
        results["d09"] = optional_missing("d09")

    # d10 教育专业相关度
    if not major:
        results["d10"] = insufficient("d10")
    elif any(h in major for h in TECH_MAJOR_HINTS) or (job_family and job_family in major):
        q10 = major_quote or degree_fallback(lines) or first
        results["d10"] = scored("d10", 8.0, q10, 0.85)
    else:
        q10 = major_quote or degree_fallback(lines) or first
        results["d10"] = scored("d10", 4.0, q10, 0.75)

    # d11 成长轨迹与学习敏锐度
    growth_re = DIM_KEYWORD_REGEX["d11"]
    growth_lines = [ln for ln in lines if growth_re.search(ln) or any(k in ln for k in ("主导", "负责人", "骨干"))]
    q11 = growth_lines[0] if growth_lines else first
    results["d11"] = scored("d11", 4 + min(5, 1.5 * len(growth_lines)), q11, 0.75 if growth_lines else 0.5)

    # 按 rubric 的维度顺序输出（若 rubric 未提供则按 id 排序）
    order = [d.get("id") for d in rubric_dims if d.get("id")] or sorted(results)
    return [results[i] for i in order if i in results]


# --------------------------------------------------------------------------- #
# 2b) 证据 v2：只选已核验 catalog evidence_id 的确定性初评/修复/审计
# --------------------------------------------------------------------------- #
_V2_SCORES: dict[str, float] = {
    "d01": 7.0,
    "d02": 7.0,
    "d03": 7.0,
    # Mock 默认只有一条量化工作行：d04=5 保持“量化影响为高危缺口”的补题/降级负例路径。
    "d04": 5.0,
    "d05": 7.0,
    "d06": 7.0,
    "d07": 7.0,
    "d08": 7.0,
    "d09": 7.0,
    "d10": 8.0,
    "d11": 7.0,
}
_V2_ASSIGN_PRIORITY: dict[str, int] = {
    "d04": 0,
    "d10": 1,
    "d05": 2,
    "d01": 3,
    "d02": 4,
    "d03": 5,
    "d06": 6,
    "d07": 7,
    "d11": 8,
    "d08": 9,
    "d09": 10,
}
_V2_DEGREE_WORDS: tuple[str, ...] = (
    "博士", "硕士", "研究生", "本科", "学士", "大专", "专科", "高中",
    "Bachelor", "Master", "PhD", "Doctor", "Associate", "大学", "学院", "学校",
    "University", "College",
)


def _v2_catalog_text(inp: dict[str, Any]) -> str:
    catalog = inp.get("evidence_catalog") or []
    return "\n".join(
        str(e.get("quote") or "") for e in catalog if isinstance(e, dict)
    )


def _v2_rule_allows(rule: dict[str, Any], entry: dict[str, Any]) -> bool:
    slots = rule.get("allowed_slots") or {}
    slot = str(entry.get("slot") or "")
    field = str(entry.get("field") or "")
    fields = slots.get(slot)
    return isinstance(fields, list) and field in fields


def _v2_content_ok(rule: dict[str, Any], entry: dict[str, Any]) -> bool:
    constraints = {str(c) for c in (rule.get("constraints") or [])}
    quote = str(entry.get("quote") or "")
    if "quantified" in constraints and not QUANT_RE.search(quote):
        # 与共享校验一致：兼容“提升 20%”这类无单位的量化写法
        if not re.search(r"(?:提升|降低|下降|减少|增加|缩短|节省|优化)\s*了?\s*\d+(?:\.\d+)?", quote):
            return False
    if "major_only" in constraints and (
        entry.get("slot") != "education" or entry.get("field") != "major"
    ):
        return False
    if "no_degree_or_school" in constraints:
        lowered = quote.casefold()
        if any(w.casefold() in lowered for w in _V2_DEGREE_WORDS):
            return False
    return True


def _score_dimensions_v2(inp: dict[str, Any]) -> list[dict[str, Any]]:
    """证据 v2 Mock 初评：只输出 evidence_ids，按规则从 catalog 确定性选唯一可核验证据。"""
    rubric_dims = list(inp.get("rubric_dims") or [])
    catalog = [
        e for e in (inp.get("evidence_catalog") or [])
        if isinstance(e, dict) and e.get("evidence_id")
    ]
    rules = {
        str(r.get("id")): r
        for r in (inp.get("dimension_rules") or [])
        if isinstance(r, dict) and r.get("id")
    }
    marker_text = _v2_catalog_text(inp)
    order_ids = [str(d.get("id")) for d in rubric_dims if d.get("id")]
    if not order_ids:
        order_ids = sorted({str(e.get("slot") or "") for e in catalog})
    assigned: dict[str, dict[str, Any]] = {}
    claimed_ids: set[str] = set()
    claimed_quotes: set[str] = set()
    for dim_id in sorted(order_ids, key=lambda x: (_V2_ASSIGN_PRIORITY.get(x, 50), order_ids.index(x))):
        rule = rules.get(dim_id) or {}
        for entry in catalog:
            eid = str(entry.get("evidence_id"))
            if eid in claimed_ids:
                continue
            quote_key = " ".join(str(entry.get("quote") or "").split())
            if not quote_key or quote_key in claimed_quotes:
                continue
            if not _v2_rule_allows(rule, entry):
                continue
            if not _v2_content_ok(rule, entry):
                continue
            assigned[dim_id] = entry
            claimed_ids.add(eid)
            claimed_quotes.add(quote_key)
            break

    results: dict[str, dict[str, Any]] = {}
    for dim_id in order_ids:
        entry = assigned.get(dim_id)
        if entry is not None:
            score = _V2_SCORES.get(dim_id, 7.0)
            if dim_id == "d05":
                # d05 年限匹配：从目录引文识别候选年数，按岗位年限要求分档（与旧 Mock 同口径）。
                try:
                    req = (inp.get("job") or {}).get("years_required")
                    years_vals = [
                        float(x) for x in re.findall(r"(\d+(?:\.\d+)?)\s*年", marker_text)
                    ]
                    if req is None:
                        score = 8.0
                    elif not years_vals:
                        score = 4.0
                    else:
                        y = max(years_vals)
                        required_years = float(req)
                        score = 8.0 if y >= required_years else (6.0 if y >= required_years - 1 else 4.0)
                except (TypeError, ValueError):
                    score = 4.0
            results[dim_id] = {
                "id": dim_id,
                "score": score,
                "status": "scored",
                "gap": "",
                "confidence": 0.82,
                "evidence_ids": [str(entry["evidence_id"])],
            }
        else:
            # 无合法证据：核心维按证据不足（不给分），可选成果维按 optional_missing（0 分）。
            core = dim_id not in ("d08", "d09")
            if core:
                results[dim_id] = {
                    "id": dim_id,
                    "score": None,
                    "status": "insufficient_evidence",
                    "gap": "缺少可核验证据",
                    "confidence": 0.3,
                    "evidence_ids": [],
                }
            else:
                results[dim_id] = {
                    "id": dim_id,
                    "score": 0.0,
                    "status": "optional_missing",
                    "gap": "",
                    "confidence": 0.9,
                    "evidence_ids": [],
                }
    # 负例：伪造 evidence_id（核心/可选），由共享校验 + repair 真实拦截。
    if "MOCK_NEG_QUOTE_CORE" in marker_text and "d03" in results:
        results["d03"].update(
            {"score": 7.0, "status": "scored", "gap": "", "evidence_ids": ["ev:mock:missing-core"]}
        )
    if "MOCK_NEG_QUOTE_OPTIONAL" in marker_text and "d08" in results:
        results["d08"].update(
            {"score": 7.5, "status": "scored", "gap": "", "evidence_ids": ["ev:mock:missing-opt"]}
        )
    return [results[i] for i in order_ids if i in results]


def _repair_evidence_v2(inp: dict[str, Any]) -> dict[str, Any]:
    """证据 v2 Mock 修复：保留原分/状态，只从候选 evidence_ids 重选。"""
    misses = [m for m in (inp.get("misses") or []) if isinstance(m, dict)]
    marker_text = _v2_catalog_text(inp)
    out: list[dict[str, Any]] = []
    for m in misses:
        mid = str(m.get("id") or "")
        candidates = [
            str(x) for x in (m.get("candidate_evidence_ids") or []) if isinstance(x, str) and x
        ]
        evidence_ids: list[str] = []
        if "MOCK_NEG_QUOTE_CORE" in marker_text and mid == "d03":
            evidence_ids = ["ev:mock:missing-core"]
        elif "MOCK_NEG_QUOTE_OPTIONAL" in marker_text and mid == "d08":
            evidence_ids = ["ev:mock:missing-opt"]
        elif candidates:
            evidence_ids = [candidates[0]]
        out.append(
            {
                "id": mid,
                "score": m.get("score"),
                "status": "scored",
                "gap": str(m.get("gap") or ""),
                "confidence": m.get("confidence"),
                "evidence_ids": evidence_ids,
            }
        )
    return {"dimensions": out}


def _evidence_audit_mock(inp: dict[str, Any]) -> dict[str, Any]:
    """独立证据审计 Mock：确定性核对 evidence_ids 是否在 catalog、是否跨维/同句复用。"""
    catalog = [e for e in (inp.get("evidence_catalog") or []) if isinstance(e, dict)]
    dims = [d for d in (inp.get("dimensions") or []) if isinstance(d, dict)]
    text = "\n".join(str(e.get("quote") or "") for e in catalog)
    if "MOCK_NEG_AUDIT_BAD_SCHEMA" in text:
        # 非法评分卡结构（缺 rubric_version/checks，confidence 类型错误）→ handler 必须显式失败
        return {"supported": True, "confidence": "high"}
    by_id = {str(e.get("evidence_id")): e for e in catalog}
    seen_ids: dict[str, str] = {}
    seen_quotes: dict[str, str] = {}
    violations: list[str] = []
    for d in dims:
        if d.get("status") != "scored":
            continue
        dim_id = str(d.get("id") or "")
        eids = [str(x) for x in (d.get("evidence_ids") or []) if isinstance(x, str)]
        if not eids:
            violations.append("empty_evidence_ids")
            continue
        for eid in eids:
            entry = by_id.get(eid)
            if entry is None:
                violations.append("evidence_id_not_in_catalog")
                continue
            if eid in seen_ids and seen_ids[eid] != dim_id:
                violations.append("cross_dimension_duplicate")
            seen_ids[eid] = dim_id
            qk = " ".join(str(entry.get("quote") or "").split())
            if qk and qk in seen_quotes and seen_quotes[qk] != dim_id:
                violations.append("same_sentence_duplicate")
            if qk:
                seen_quotes[qk] = dim_id
    if "MOCK_NEG_AUDIT_UNSUPPORTED" in text:
        violations.append("mock_unsupported")
    supported = not violations
    confidence = 0.82 if supported else 0.95
    if "MOCK_NEG_AUDIT_LOW" in text:
        supported = True
        confidence = 0.3
    return {
        "supported": supported,
        "confidence": confidence,
        "checks": [
            "evidence_ids_in_catalog" if supported else f"violations:{','.join(dict.fromkeys(violations))}",
            "no_cross_dimension_duplicate",
            "no_same_sentence_duplicate",
        ],
        "reason": "mock 独立审计：证据引用与已核验目录一致" if supported else "mock 独立审计：发现证据引用问题",
        "rubric_version": "evidence-dimensions-v1",
    }


def degree_fallback(lines: list[str]) -> str:
    for ln in lines:
        if any(kw in ln for kw in ("本科", "硕士", "博士", "学士", "大专", "专科", "研究生")):
            return ln
    return ""


# --------------------------------------------------------------------------- #
# 3) 蓝军独立复评
# --------------------------------------------------------------------------- #
def _blue_team_review(inp: dict[str, Any]) -> dict[str, Any]:
    text = _doc_text(inp)
    markers = find_mock_markers(text)
    dims = _score_dimensions(inp)
    scores: dict[str, float | None] = {
        d["id"]: (float(d["score"]) if d["status"] == "scored" and d["score"] is not None else None)
        for d in dims
    }
    initial = inp.get("initial")
    if isinstance(initial, dict) and any(str(k).startswith("d") for k in initial):
        # 证据 v2 初评由目录驱动；Mock 蓝军保留旧文本基线补齐缺失维度，
        # 并以 initial 覆盖已有维度，使完整初评可比、正常简历不触发复评。
        for key, value in initial.items():
            scores[str(key)] = (
                None
                if value is None
                else (float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None)
            )
    if "MOCK_NEG_REFLECT" in markers and scores.get("d01") is not None:
        scores["d01"] = max(0.0, float(scores["d01"]) - 2.0)
    return {"scores": scores, "note": "蓝军独立复评（mock 确定性）"}


# --------------------------------------------------------------------------- #
# 4) 题单草稿 / 补题（模拟 LLM 生成；校验与覆盖由代码完成）
# --------------------------------------------------------------------------- #
def _build_questions(inp: dict[str, Any]) -> list[dict[str, Any]]:
    job = inp.get("job") or {}
    text = _doc_text(inp)
    markers = find_mock_markers(text)
    round_no = int(inp.get("round", 0))
    quota: dict[str, int] = dict(inp.get("difficulty_quota") or {"基础": 4, "进阶": 4, "挑战": 2})
    difficulties: list[str] = []
    for level in ("基础", "进阶", "挑战"):
        difficulties.extend([level] * int(quota.get(level, 0)))
    if not difficulties:
        difficulties = ["基础"] * 10
    count = len(difficulties)

    required_gaps: list[str] = [str(g) for g in (inp.get("required_gaps") or [])]
    gap_texts: dict[str, str] = {str(k): str(v) for k, v in (inp.get("gap_texts") or {}).items()}
    must_have: list[str] = [str(m) for m in (job.get("must_have") or []) if str(m).strip()]
    evidence_ids: list[str] = [str(e) for e in (inp.get("evidence_ids") or []) if str(e).strip()]
    title = str(job.get("title") or "目标岗位")
    domain = str(job.get("domain") or "")

    drop_gaps = False
    if "MOCK_NEG_QUESTIONS_UNQUALIFIED" in markers:
        drop_gaps = True
    if "MOCK_NEG_QUESTIONS_FIXABLE" in markers and round_no == 0:
        drop_gaps = True

    questions: list[dict[str, Any]] = []
    for i in range(count):
        mh_refs = [m for j, m in enumerate(must_have) if j % count == i]
        gap_refs = [] if drop_gaps else [g for j, g in enumerate(required_gaps) if j % count == i]
        angle = QUESTION_ANGLES[i % len(QUESTION_ANGLES)]
        if i >= len(QUESTION_ANGLES):
            angle = f"{angle}（进阶第{i // len(QUESTION_ANGLES) + 1}组）"
        topic_bits = list(mh_refs) + [gap_texts.get(g, g) for g in gap_refs]
        if not topic_bits:
            topic_bits = [f"{title}岗位核心能力" + (f"（{domain}领域）" if domain else "")]
        topics = "、".join(dict.fromkeys(topic_bits))
        qid = f"q{i + 1}" if round_no == 0 else f"r{round_no}-q{i + 1}"
        question = (
            f"请围绕【{topics}】结合你在「{title}」相关经历，具体谈谈在「{angle}」上的做法、判断依据与最终结果。"
        )
        if round_no > 0:
            # F-07：补题轮整份重出且不得与上一轮题干完全相同；Mock 用轮次后缀体现“重新命题”。
            question = f"{question}（补题第{round_no}轮）"
        ev_refs = [evidence_ids[i % len(evidence_ids)]] if evidence_ids else []
        resume_refs = evidence_ids[:3]
        category = QUESTION_CATEGORIES[i % len(QUESTION_CATEGORIES)]
        questions.append(
            {
                "id": qid,
                "question": question,
                "category": category,
                "why_this_candidate": f"候选人材料在【{topics}】上存在待核验证据或缺口（{angle}），用于确认真实性与深度。",
                "assess_points": [
                    f"{topics} 的真实使用证据与个人贡献",
                    "关键决策、取舍依据与边界条件",
                    "最终结果、量化指标与复盘反思",
                ],
                "difficulty": difficulties[i],
                "anchors": {
                    "5": "能给出完整场景、关键取舍与可验证结果，经得起连续追问",
                    "3": "能说明主要过程与个人贡献，但细节或量化不足",
                    "1": "只能复述概念或他人成果，无法给出真实场景与数据",
                },
                "follow_ups": [
                    "当时遇到的最大失败或回退是什么？你是如何定位与解决的？",
                    "如果重做一次，你会改变哪一个关键决策？为什么？",
                ],
                "reference_answer_outline": "背景与目标 → 方案对比 → 个人职责与关键取舍 → 结果数据 → 复盘与改进",
                "must_have_refs": mh_refs,
                "target_gaps": gap_refs,
                "resume_refs": resume_refs,
                "evidence_refs": ev_refs,
            }
        )
    return questions


# --------------------------------------------------------------------------- #
# 场景二：模拟面试（输入感知 Mock；判断类不读人设，compose 才用角色风格）
# --------------------------------------------------------------------------- #
INTERVIEW_METRIC_RE = re.compile(
    r"\d+(?:\.\d+)?\s*(?:%|％|倍|万|亿|ms|秒|分钟|小时|天|人|次|个|项|QPS|qps|TPS|tps)",
    re.IGNORECASE,
)
INTERVIEW_VAGUE_WORDS: tuple[str, ...] = (
    "不太清楚", "不清楚", "不知道", "忘了", "没做过", "差不多", "还行", "一般吧", "随便",
)
# 改口/矛盾标记词（Mock 输入感知：仅当此前已有作答轮次且当前回答命中时才产出矛盾）
INTERVIEW_CONTRADICTION_WORDS: tuple[str, ...] = (
    "不是", "改口", "更正", "收回", "其实之前", "之前说错", "说错了", "并非", "我前面说错",
)
# 强制非法计划测试钩子（写入候选人当轮回答即可触发 Mock 产出非法动作，供 validator/fallback 验收）
MOCK_NEG_PLAN_MARKERS: tuple[str, ...] = (
    "MOCK_NEG_PLAN_ACTION",
    "MOCK_NEG_PLAN_QID",
    "MOCK_NEG_PLAN_TURN3",
    "MOCK_NEG_PLAN_ASK_AT_END",
    "MOCK_NEG_PLAN_OVER",
)

# 3 个白名单角色的风格模板（与 interview_graph.PERSONA_STYLES 同口径，此处独立定义避免循环依赖）
MOCK_INTERVIEW_STYLES: dict[str, dict[str, str]] = {
    "strict_tech_director": {
        "label": "严格技术总监",
        "opening": "我是本场面试官。请用具体事实和数据回答，不要泛泛而谈。第一题：{question}",
        "ask_new": "下一题，直接讲重点：{question}",
        "follow_up": "这个回答太笼统。就刚才的问题再具体说说：{question}",
        "probe_evidence": "你提到了数字，请说明口径、你的个人贡献和验证方式：{question}",
        "challenge_contradiction": "你的回答存在前后不一致，请解释取舍依据：{question}",
        "transition_phase": "这部分先到这里，进入下一环节：{question}",
        "end_interview": "面试结束。感谢你的时间，后续结论由 HR 通知。",
    },
    "friendly_hr": {
        "label": "亲和 HR",
        "opening": "你好，我是今天的面试官，放轻松，我们像聊天一样开始。第一个问题：{question}",
        "ask_new": "谢谢你刚才的分享，我们来看下一个问题：{question}",
        "follow_up": "谢谢，能再多讲一点点吗？我想更了解：{question}",
        "probe_evidence": "你刚才提到了一些成果，方便举个小例子说明吗？{question}",
        "challenge_contradiction": "我注意到这里和前面说的不太一样，能帮我理一理吗？{question}",
        "transition_phase": "好的，我们轻松进入下一部分：{question}",
        "end_interview": "今天的问题就到这里啦，谢谢你真诚的分享，请等待后续通知。",
    },
    "structured_hiring_manager": {
        "label": "结构化招聘经理",
        "opening": "你好，本场面试按结构化提纲进行，每道题我都会记录要点。第一题：{question}",
        "ask_new": "下一题（请按情境-任务-行动-结果组织回答）：{question}",
        "follow_up": "请按 STAR 结构补充刚才问题的行动与结果：{question}",
        "probe_evidence": "请补充可量化的结果和验证方式：{question}",
        "challenge_contradiction": "请对照之前陈述，解释矛盾点与决策依据：{question}",
        "transition_phase": "切换到下一考察维度：{question}",
        "end_interview": "结构化面试环节结束，感谢配合，评估结论将由 HR 统一反馈。",
    },
}


def _interview_sentences(text: str) -> list[str]:
    """把回答切成原文中真实存在的句子片段（保证 quote 可逐字回验）。"""
    parts = [p.strip() for p in re.split(r"[。！？!?\n；;]+", text) if p and p.strip()]
    return [p for p in parts if p]


def _interview_pick_quote(text: str, sentences: list[str], *, prefer_metric: bool) -> str:
    """从原文句子中挑一条引用：优先含量化指标，其次首句。"""
    if prefer_metric:
        for s in sentences:
            if INTERVIEW_METRIC_RE.search(s):
                return s
    return sentences[0] if sentences else ""


def _interview_is_vague(text: str) -> bool:
    if len(text) < 15:
        return True
    return any(w in text for w in INTERVIEW_VAGUE_WORDS)


def _interview_analyze(inp: dict[str, Any]) -> dict[str, Any]:
    text = _doc_text(inp).strip()
    sentences = _interview_sentences(text)
    has_metric = bool(INTERVIEW_METRIC_RE.search(text))
    vague = _interview_is_vague(text)
    turn_no = int(inp.get("turn_no") or 1)
    # 矛盾检测（Mock 输入感知）：回答中出现改口/否认标记且此前已有作答轮次时触发
    recent = [r for r in (inp.get("recent_history") or []) if isinstance(r, dict)]
    prior_turns = [int(r.get("turn_no") or 0) for r in recent if int(r.get("turn_no") or 0) < turn_no]
    contradictions: list[dict[str, Any]] = []
    if prior_turns and text:
        for sentence in sentences:
            if any(w in sentence for w in INTERVIEW_CONTRADICTION_WORDS):
                with_turn_no = max(prior_turns)
                contradictions.append(
                    {
                        "with_turn_no": with_turn_no,
                        "summary": f"与第{with_turn_no}轮陈述不一致：{sentence[:40]}",
                        "quote": sentence,
                    }
                )
                break
    needs = (not text) or vague or not has_metric or bool(contradictions)
    quote = _interview_pick_quote(text, sentences, prefer_metric=has_metric)
    if contradictions:
        # 矛盾句优先作为证据引用（保证 quote 可在当轮回答原文定位）
        quote = contradictions[0]["quote"]
    summary = (quote or text)[:60] if text else "无有效回答"
    claims = [s[:50] for s in sentences[:3]]
    metrics = [m.group(0).strip() for m in INTERVIEW_METRIC_RE.finditer(text)]
    evidence_quotes = [{"quote": quote}] if quote else []
    memory_facts = (
        [{"fact": f"候选人陈述：{summary}", "turn_no": turn_no, "quote": quote}]
        if quote
        else []
    )
    if not text:
        follow_reason = "回答为空，需要请候选人作答"
    elif contradictions:
        follow_reason = f"回答与第{contradictions[0]['with_turn_no']}轮陈述存在矛盾，需要当场核对"
    elif vague:
        follow_reason = "回答过于笼统，缺少具体事实与个人贡献"
    elif not has_metric:
        follow_reason = "回答缺少可量化结果，需要追问证据"
    else:
        follow_reason = "回答包含具体事实与量化结果，可继续下一题"
    return {
        "answer_summary": summary,
        "claims": claims,
        "evidence_quotes": evidence_quotes,
        "metrics": metrics,
        "contradictions": contradictions,
        "memory_facts": memory_facts,
        "needs_follow_up": needs,
        "follow_up_reason": follow_reason,
    }


def _interview_plan(inp: dict[str, Any]) -> dict[str, Any]:
    allowed = [str(a) for a in (inp.get("allowed_actions") or []) if isinstance(a, str) and a.strip()]
    analysis = inp.get("analysis") if isinstance(inp.get("analysis"), dict) else {}
    needs = bool(analysis.get("needs_follow_up"))
    metrics = analysis.get("metrics") if isinstance(analysis.get("metrics"), list) else []
    contradictions = analysis.get("contradictions") if isinstance(analysis.get("contradictions"), list) else []
    fu_count = int(inp.get("follow_up_count") or 0)
    fu_max = int(inp.get("follow_up_per_question_max") or 0)
    turn_no = int(inp.get("turn_no") or 0)
    total_max = int(inp.get("total_turns_max") or 12)
    current_qid = str(inp.get("current_question_id") or "")
    remaining = [q for q in (inp.get("remaining_questions") or []) if isinstance(q, dict)]
    text = _doc_text(inp)

    def _pick(preferred: tuple[str, ...]) -> str:
        for cand in preferred:
            if cand in allowed:
                return cand
        return allowed[0] if allowed else preferred[0]

    fallback_action = _pick(("ask_new", "transition_phase", "end_interview"))
    next_q = remaining[0] if remaining else {}
    next_qid = str(next_q.get("id") or next_q.get("question_id") or "")

    # 非法计划测试钩子：优先级高于正常规则（validator 必须拒绝并走确定性 fallback）
    if "MOCK_NEG_PLAN_ACTION" in text:
        return {
            "action": "hack_score",
            "target_question_id": current_qid,
            "focus": "强制非法动作",
            "reason": "MOCK_NEG_PLAN_ACTION 测试钩子",
            "fallback_action": fallback_action,
        }
    if "MOCK_NEG_PLAN_QID" in text:
        return {
            "action": _pick(("ask_new", "transition_phase", "follow_up")),
            "target_question_id": "q-nonexistent",
            "focus": "强制未知题号",
            "reason": "MOCK_NEG_PLAN_QID 测试钩子",
            "fallback_action": fallback_action,
        }
    if "MOCK_NEG_PLAN_TURN3" in text:
        return {
            "action": _pick(("follow_up", "probe_evidence", "challenge_contradiction")),
            "target_question_id": current_qid,
            "focus": "强制超额追问",
            "reason": "MOCK_NEG_PLAN_TURN3 测试钩子",
            "fallback_action": fallback_action,
        }
    if "MOCK_NEG_PLAN_ASK_AT_END" in text:
        return {
            "action": _pick(("ask_new", "transition_phase", "end_interview")),
            "target_question_id": current_qid,
            "focus": "轮次用尽仍推进下一题",
            "reason": "MOCK_NEG_PLAN_ASK_AT_END 测试钩子",
            "fallback_action": fallback_action,
        }
    if "MOCK_NEG_PLAN_OVER" in text:
        return {
            "action": _pick(("ask_new", "transition_phase", "end_interview")),
            "target_question_id": next_qid or current_qid,
            "focus": "总轮次超上限仍推进",
            "reason": "MOCK_NEG_PLAN_OVER 测试钩子",
            "fallback_action": fallback_action,
        }

    if turn_no + 1 >= total_max or not remaining:
        return {
            "action": "end_interview",
            "target_question_id": "",
            "focus": "结束面试并进入评估",
            "reason": "已达到轮次上限或没有剩余问题",
            "fallback_action": fallback_action,
        }
    if contradictions and fu_count < fu_max and "challenge_contradiction" in allowed:
        first = next((c for c in contradictions if isinstance(c, dict)), {})
        with_turn_no = int(first.get("with_turn_no") or 1)
        summary = str(first.get("summary") or "前后陈述不一致")
        quote = str(first.get("quote") or "")
        focus = f"第{with_turn_no}轮陈述与当前回答不一致：{summary}"
        if quote:
            focus += f"（当前引用：{quote[:60]}）"
        return {
            "action": "challenge_contradiction",
            "target_question_id": current_qid,
            "focus": focus,
            "reason": f"检测到与第{with_turn_no}轮的矛盾，需要当场核对",
            "fallback_action": fallback_action,
        }
    if needs and fu_count < fu_max:
        action = _pick(
            ("probe_evidence", "follow_up", "challenge_contradiction")
            if metrics
            else ("follow_up", "probe_evidence", "challenge_contradiction")
        )
        focus = "围绕当前回答补充事实、个人贡献与可验证数据"
        reason = str(analysis.get("follow_up_reason") or "回答需要追问证据")
        # 记忆引用：优先引用更早轮次的事实（第 2 轮事实可在后续追问中被引用）
        facts = [f for f in (inp.get("memory_facts") or []) if isinstance(f, dict)]
        next_turn = turn_no + 1
        prior = [
            f
            for f in facts
            if 1 <= int(f.get("turn_no") or 0) < next_turn and str(f.get("fact") or "").strip()
        ]
        if prior:
            prior.sort(key=lambda f: int(f.get("turn_no") or 0))
            # 优先引用第 2 轮事实（跨轮记忆可核对），否则引用最早一条
            old = next((f for f in prior if int(f.get("turn_no") or 0) == 2), prior[0])
            old_turn = int(old.get("turn_no") or 0)
            old_quote = str(old.get("quote") or old.get("fact") or "").strip()[:50]
            focus = f"你在第{old_turn}轮提到「{old_quote}」，请结合当前回答补充具体事实与可验证结果"
            reason = f"{reason}；引用第{old_turn}轮记忆事实"
        return {
            "action": action,
            "target_question_id": current_qid,
            "focus": focus,
            "reason": reason,
            "fallback_action": fallback_action,
        }
    target = next_qid
    action = _pick(("ask_new", "transition_phase", "end_interview"))
    return {
        "action": action,
        "target_question_id": target,
        "focus": str(next_q.get("question") or "继续下一道面试题")[:60],
        "reason": "当前问题已获得较完整回答，进入下一题" if current_qid else "开始第一道题",
        "fallback_action": fallback_action,
    }


def _interview_compose(inp: dict[str, Any]) -> dict[str, Any]:
    persona_id = str(inp.get("persona_id") or "")
    style = MOCK_INTERVIEW_STYLES.get(persona_id) or MOCK_INTERVIEW_STYLES["structured_hiring_manager"]
    action = str(inp.get("action") or "end_interview")
    question = str(inp.get("question") or "")
    turn_no = int(inp.get("turn_no") or 0)
    if action == "end_interview":
        reply = style["end_interview"]
    elif action in ("ask_new", "transition_phase"):
        template = style["opening"] if turn_no == 0 else style[action]
        reply = template.format(question=question)
    elif action in ("follow_up", "probe_evidence", "challenge_contradiction"):
        template = style.get(action) or style["follow_up"]
        reply = template.format(question=question)
        focus = str(inp.get("focus") or "").strip()
        if focus:
            # 把记忆引用/矛盾核对依据带进回复，便于报告与验收核对轮次与原文
            reply = f"{reply}\n（追问依据：{focus[:120]}）"
    else:
        reply = style["ask_new"].format(question=question)
    return {"reply": reply, "tone": style["label"]}


def _interview_evaluate(inp: dict[str, Any]) -> dict[str, Any]:
    text = _doc_text(inp).strip()
    sentences = _interview_sentences(text)
    has_metric = bool(INTERVIEW_METRIC_RE.search(text))
    vague = _interview_is_vague(text)
    dims = [d for d in (inp.get("dimensions") or []) if isinstance(d, dict) and str(d.get("id") or "").strip()]
    quote = _interview_pick_quote(text, sentences, prefer_metric=has_metric)

    if not text or len(text) < 4:
        base: float | None = None
    elif vague:
        base = 3.0
    elif has_metric and len(text) >= 30:
        base = 8.0
    elif has_metric:
        base = 7.0
    elif len(text) >= 30:
        base = 6.0
    else:
        base = 5.0

    def _level(score: float | None) -> str:
        if score is None:
            return "unexamined"
        if score >= 7:
            return "excellent"
        if score >= 4:
            return "pass"
        return "fail"

    offsets = (0.0, -0.5, 0.5, -0.3, 0.3)
    dim_scores: list[dict[str, Any]] = []
    unexamined: list[str] = []
    for idx, dim in enumerate(dims):
        did = str(dim["id"])
        if base is None:
            unexamined.append(did)
            dim_scores.append(
                {
                    "dimension_id": did,
                    "score": None,
                    "level": "unexamined",
                    "quote": "",
                    "rationale": "回答内容不足，未充分考察该维度",
                }
            )
            continue
        score = max(0.0, min(10.0, round(base + offsets[idx % len(offsets)], 1)))
        dim_scores.append(
            {
                "dimension_id": did,
                "score": score,
                "level": _level(score),
                "quote": quote,
                "rationale": ("回答包含可验证的量化结果与个人贡献" if has_metric else "回答包含一定事实描述，但量化证据不足"),
            }
        )
    if base is None:
        communication = {"score": None, "level": "unexamined", "quote": "", "rationale": "无有效回答，无法评估表达"}
        notes = "候选人未给出有效回答"
    else:
        communication = {
            "score": base,
            "level": _level(base),
            "quote": quote,
            "rationale": "表达基本清晰" if not vague else "表达较笼统，需要追问细节",
        }
        notes = f"共评估 {len(dim_scores)} 个维度；回答长度 {len(text)} 字；量化指标 {1 if has_metric else 0} 处"
    return {
        "dimension_scores": dim_scores,
        "communication": communication,
        "unexamined_dimension_ids": unexamined,
        "notes": notes,
    }


# --------------------------------------------------------------------------- #
# 分发
# --------------------------------------------------------------------------- #
# --------------------------------------------------------------------------- #
# 证据 v2：简历证据抽取（resume_extract）确定性输入感知 Mock
# --------------------------------------------------------------------------- #
MOCK_NEG_EXTRACT_MARKERS: tuple[str, ...] = (
    "MOCK_NEG_EXTRACT_BAD_SCHEMA",
    "MOCK_NEG_EXTRACT_MISSING_SLOT",
    "MOCK_NEG_EXTRACT_EXTRA_SECTIONS",
    "MOCK_NEG_EXTRACT_BAD_FIELD",
    "MOCK_NEG_EXTRACT_BAD_QUOTE",
    "MOCK_NEG_EXTRACT_CROSS_SECTION",
)

_EXTRACT_SLOT_CATEGORIES = {
    "basic_info": "basic_info",
    "education": "education",
    "work_experience": "work_experience",
    "project_experience": "project_experience",
    "skills": "skills",
    "open_source": "open_source",
    "publications": "publications_patents",
    "patents": "publications_patents",
    "awards": "awards_certifications",
    "certifications": "awards_certifications",
    "self_evaluation": "self_evaluation",
}

_BASIC_FIELD_ALIASES = {
    "姓名": "姓名",
    "name": "姓名",
    "电话": "电话",
    "手机": "电话",
    "联系电话": "电话",
    "phone": "电话",
    "邮箱": "邮箱",
    "email": "邮箱",
    "Email": "邮箱",
    "求职意向": "求职意向",
    "求职期望": "求职意向",
    "期望职位": "求职意向",
    "期望城市": "期望城市",
    "所在城市": "期望城市",
    "工作年限": "工作年限",
}

_KV_LINE_RE = re.compile(r"^([^:：]{1,16})[:：]\s*(.*)$")
_BULLET_RE = re.compile(r"^(?:[-*•·]|\d+[.、)])\s*")
_YEAR_RE = re.compile(r"(?:19|20)\d{2}")
_URL_RE = re.compile(r"https?://[^\s，,；;]+")
_RANGE_RE = re.compile(
    r"((?:19|20)\d{2}(?:\s*[.\-/年]\s*\d{1,2}\s*月?)?)\s*(?:-|—|–|~|～|至|到|—)\s*"
    r"((?:19|20)\d{2}(?:\s*[.\-/年]\s*\d{1,2}\s*月?)?|至今|现在|present|Present)"
)


def _extract_sections(inp: dict[str, Any]) -> list[dict[str, Any]]:
    raw = inp.get("sections")
    result: list[dict[str, Any]] = []
    if isinstance(raw, list):
        for idx, sec in enumerate(raw):
            if not isinstance(sec, dict):
                continue
            text = str(sec.get("text_redacted") or "")
            result.append(
                {
                    "section_id": str(sec.get("section_id") or f"sec-{idx:02d}"),
                    "label": str(sec.get("label") or f"章节{idx + 1}"),
                    "category": str(sec.get("category") or ""),
                    "text_redacted": text,
                }
            )
    return result


def _extract_clean_lines(text: str, label: str = "") -> list[str]:
    lines: list[str] = []
    skip_label = label.strip()
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#"):
            continue
        if skip_label and line == skip_label:
            continue
        if _BULLET_RE.sub("", line) == "":
            continue
        lines.append(line)
    return lines


def _split_kv(line: str) -> tuple[str, str] | None:
    m = _KV_LINE_RE.match(line)
    if not m:
        return None
    key = _BULLET_RE.sub("", m.group(1)).strip()
    if not key or len(key) > 14:
        return None
    return key, m.group(2).strip()


def _split_items(text: str) -> list[str]:
    parts = re.split(r"[,，、;；/|]+", str(text or ""))
    return [p.strip() for p in parts if p.strip()]


def _split_blocks(lines: list[str], *, split_markers: tuple[str, ...] = ()) -> list[list[str]]:
    """按空行/或关键前缀切分条目块；无空行时按 markers 行切成多块。"""
    blocks: list[list[str]] = []
    cur: list[str] = []
    for line in lines:
        if not cur:
            cur = [line]
            continue
        starts_new = (not line.startswith(("-", "*", "•", "·"))) and any(
            line.startswith(marker) or f"{marker}：" in line or f"{marker}:" in line
            for marker in split_markers
        )
        if starts_new:
            blocks.append(cur)
            cur = [line]
        else:
            cur.append(line)
    if cur:
        blocks.append(cur)
    return [b for b in blocks if b]


def _parse_range(text: str) -> tuple[str, str]:
    m = _RANGE_RE.search(str(text or ""))
    if m:
        start = re.sub(r"\s*[.\-/年]\s*", ".", m.group(1)).strip(". ")
        end_raw = m.group(2)
        end = "至今" if end_raw in ("至今", "现在", "present", "Present") else re.sub(
            r"\s*[.\-/年]\s*", ".", end_raw
        ).strip(". ")
        return start, end
    years = _YEAR_RE.findall(str(text or ""))
    if len(years) >= 2:
        return years[0], years[1]
    if len(years) == 1:
        return years[0], ""
    return "", ""


def _add_field_ev(evidence: list[dict[str, Any]], field: str, quote: str, section_id: str) -> None:
    clean_quote = str(quote or "").strip()
    if not clean_quote:
        return
    item = {"field": field, "quote": clean_quote, "section_id": section_id}
    if item not in evidence:
        evidence.append(item)


def _extract_basic(section: dict[str, Any]) -> dict[str, Any]:
    sid = section["section_id"]
    lines = _extract_clean_lines(section["text_redacted"], section["label"])
    items: list[dict[str, Any]] = []
    for line in lines:
        kv = _split_kv(line)
        if kv is None:
            continue
        raw_key, value = kv
        field = _BASIC_FIELD_ALIASES.get(raw_key)
        if not field or not value:
            continue
        items.append(
            {
                "field": field,
                "value": value,
                "evidence": [{"quote": line, "section_id": sid}],
            }
        )
    return {"present": bool(items), "items": items if items else []}


def _extract_education(section: dict[str, Any]) -> dict[str, Any]:
    sid = section["section_id"]
    lines = _extract_clean_lines(section["text_redacted"], section["label"])
    if not lines:
        return {"present": False, "items": []}
    blocks: list[list[str]] = []
    cur: list[str] = []
    for line in lines:
        if re.search(r"(大学|学院|学校|University|College)", line) and cur and any(
            re.search(r"(大学|学院|学校|University|College)", x) for x in cur
        ):
            blocks.append(cur)
            cur = [line]
        else:
            cur.append(line)
    if cur:
        blocks.append(cur)

    items: list[dict[str, Any]] = []
    for block in blocks:
        school = major = degree = start = end = ""
        highlights: list[str] = []
        evidence: list[dict[str, Any]] = []
        # 跳过前导基本信息等非教育行：仅 Block 内出现教育信号后才开始收集。
        education_started = False
        for line in block:
            line_has_signal = bool(
                re.search(r"(?:学校|院校|大学|学院|University|College)", line)
                or re.search(r"(博士|硕士|研究生|本科|学士|大专|专科|高中)", line)
                or re.search(r"专业[:：]?", line)
                or re.search(rf"({'|'.join(MAJOR_LEXICON)})", line)
                or _RANGE_RE.search(line)
            )
            if not education_started and not line_has_signal:
                continue
            education_started = True
            kv = _split_kv(line)
            value = kv[1] if kv else line
            key = kv[0] if kv else ""
            m_school = re.search(r"(?:学校|院校)[:：]?\s*(.+)", value) or (
                re.search(r"^(.+?(?:大学|学院|学校|University|College))", value)
            )
            if m_school and not school:
                school = m_school.group(1).strip(" -，,")
                _add_field_ev(evidence, "school", line, sid)
            m_deg = re.search(r"(博士|硕士|研究生|本科|学士|大专|专科|高中)", value)
            if m_deg and not degree:
                degree = m_deg.group(1)
                _add_field_ev(evidence, "degree", line, sid)
            m_major = re.search(r"专业[:：]?\s*([^\s，,;；|]+)", value) or re.search(
                rf"({'|'.join(MAJOR_LEXICON)})", value
            )
            if m_major and not major:
                major = m_major.group(1).strip()
                # 证据 v2：d10 只允许 education.major，且引文不得含院校/学历词，故只引专业文本本身。
                _add_field_ev(evidence, "major", major, sid)
            m_range = _RANGE_RE.search(value)
            if m_range and not start:
                start, end = _parse_range(value)
                _add_field_ev(evidence, "start", line, sid)
                if end:
                    _add_field_ev(evidence, "end", line, sid)
            if not (m_school or m_deg or m_major or m_range) or key:
                if not (m_school or m_deg or m_major or m_range):
                    clean = _BULLET_RE.sub("", line).strip()
                    if clean and clean not in (school, major, degree):
                        highlights.append(clean)
                        _add_field_ev(evidence, "highlights", line, sid)
        if not (school or major or degree or start or end or highlights):
            # 无教育信号的空块/前导块不伪造条目（空章节需保持 present:false）。
            continue
        items.append(
            {
                "school": school,
                "major": major,
                "degree": degree,
                "start": start,
                "end": end,
                "highlights": highlights,
                "evidence": evidence,
            }
        )
    return {"present": bool(items), "items": items}


def _extract_experience(section: dict[str, Any], *, project: bool) -> dict[str, Any]:
    sid = section["section_id"]
    lines = _extract_clean_lines(section["text_redacted"], section["label"])
    if not lines:
        return {"present": False, "items": []}
    if project:
        split_markers = ("项目名称", "项目", "###", "项目一", "项目二", "项目三", "项目四", "Project")
    else:
        split_markers = ("公司", "单位", "公司名称", "###", "工作单位", "Company")
    blocks = _split_blocks(lines, split_markers=split_markers)
    # 空行分块：若文本本身有空行，用空行优先
    raw_blocks: list[list[str]] = []
    cur: list[str] = []
    for raw in section["text_redacted"].splitlines():
        line = raw.strip()
        if not line:
            if cur:
                raw_blocks.append(cur)
                cur = []
            continue
        if line.startswith("#"):
            continue
        if section["label"].strip() and line == section["label"].strip():
            continue
        cur.append(line)
    if cur:
        raw_blocks.append(cur)
    if len(raw_blocks) > 1:
        blocks = raw_blocks

    items: list[dict[str, Any]] = []
    for block in blocks:
        fields_map: dict[str, list[str]] = {}
        quote_map: dict[str, list[str]] = {}
        last_key = ""
        for line in block:
            kv = _split_kv(line)
            if kv is not None:
                key, value = kv
                if project:
                    if key in ("项目名称", "名称", "项目"):
                        norm = "name"
                    elif key in ("角色", "担任", "职位"):
                        norm = "role"
                    elif key in ("时间", "起止时间", "项目时间"):
                        norm = "time"
                    elif key in ("背景", "项目背景", "项目描述", "简介"):
                        norm = "background"
                    elif key in ("职责", "工作内容", "主要职责", "负责", "项目职责"):
                        norm = "responsibilities"
                    elif key in ("业绩", "成果", "成就", "亮点", "项目成果"):
                        norm = "achievements"
                    elif key in ("技术栈", "技术", "使用技术"):
                        norm = "tech_stack"
                    elif key in ("链接", "地址", "URL", "url"):
                        norm = "links"
                    else:
                        norm = ""
                else:
                    if key in ("公司", "单位", "公司名称"):
                        norm = "company"
                    elif key in ("职位", "岗位", "角色", "担任"):
                        norm = "role"
                    elif key in ("时间", "起止时间", "在职时间"):
                        norm = "time"
                    elif key in ("职责", "工作内容", "主要职责", "负责"):
                        norm = "responsibilities"
                    elif key in ("业绩", "成果", "成就", "亮点"):
                        norm = "achievements"
                    elif key in ("技术栈", "技术", "使用技术"):
                        norm = "tech_stack"
                    else:
                        norm = ""
                if norm:
                    last_key = norm
                    if value:
                        fields_map.setdefault(norm, []).append(value)
                        quote_map.setdefault(norm, []).append(line)
                    continue
            # 续行/无键行
            clean = _BULLET_RE.sub("", line).strip()
            if not clean:
                continue
            if last_key in ("responsibilities", "achievements", "tech_stack", "links"):
                fields_map.setdefault(last_key, []).append(clean)
                quote_map.setdefault(last_key, []).append(line)
            elif last_key == "background":
                fields_map.setdefault("background", []).append(clean)
                quote_map.setdefault("background", []).append(line)
            else:
                # 无键首行：项目名/公司名兜底
                default_key = "name" if project else "company"
                if default_key not in fields_map:
                    fields_map[default_key] = [clean]
                    quote_map[default_key] = [line]
                    last_key = default_key
                else:
                    fields_map.setdefault("responsibilities", []).append(clean)
                    quote_map.setdefault("responsibilities", []).append(line)
                    last_key = "responsibilities"
            # 证据 v2：含可量化结果的无键/续行同时归入 achievements，供 d04/成果类维度选用。
            if QUANT_RE.search(clean):
                if clean not in (fields_map.get("achievements") or []):
                    fields_map.setdefault("achievements", []).append(clean)
                if line not in (quote_map.get("achievements") or []):
                    quote_map.setdefault("achievements", []).append(line)

        evidence: list[dict[str, Any]] = []
        time_text = " ".join(fields_map.get("time") or [])
        start, end = _parse_range(time_text) if time_text else ("", "")
        if "time" in fields_map:
            for q in quote_map.get("time", []):
                _add_field_ev(evidence, "start", q, sid)
                if end:
                    _add_field_ev(evidence, "end", q, sid)
        elif not time_text:
            # 证据 v2：plain 行里的“2021.03-2023.06”等时间范围也提供 start/end 证据。
            for range_line in block:
                if not _RANGE_RE.search(range_line):
                    continue
                parsed_start, parsed_end = _parse_range(range_line)
                if parsed_start or parsed_end:
                    start, end = parsed_start, parsed_end
                    _add_field_ev(evidence, "start", range_line, sid)
                    if end:
                        _add_field_ev(evidence, "end", range_line, sid)
                    break

        def _first(key: str) -> str:
            vals = fields_map.get(key) or []
            return vals[0].strip() if vals else ""

        if project:
            item: dict[str, Any] = {
                "name": _first("name"),
                "role": _first("role"),
                "start": start,
                "end": end,
                "background": " ".join(fields_map.get("background") or []).strip(),
                "responsibilities": [v for v in fields_map.get("responsibilities") or [] if v],
                "achievements": [v for v in fields_map.get("achievements") or [] if v],
                "tech_stack": [],
                "links": [],
                "evidence": evidence,
            }
            for key, field in (("name", "name"), ("role", "role"), ("background", "background")):
                for q in quote_map.get(key, [])[:1]:
                    _add_field_ev(evidence, field, q, sid)
            for key, field in (
                ("responsibilities", "responsibilities"),
                ("achievements", "achievements"),
            ):
                for q in quote_map.get(key, []):
                    _add_field_ev(evidence, field, q, sid)
            for q in quote_map.get("tech_stack", []):
                _add_field_ev(evidence, "tech_stack", q, sid)
                for token in _split_items(" ".join(fields_map.get("tech_stack") or [])):
                    if token and token not in item["tech_stack"]:
                        item["tech_stack"].append(token)
            for q in quote_map.get("links", []):
                _add_field_ev(evidence, "links", q, sid)
                for tok in re.findall(r"https?://[^\s，,；;]+", " ".join(fields_map.get("links") or [])):
                    if tok not in item["links"]:
                        item["links"].append(tok)
        else:
            item = {
                "company": _first("company"),
                "role": _first("role"),
                "start": start,
                "end": end,
                "responsibilities": [v for v in fields_map.get("responsibilities") or [] if v],
                "achievements": [v for v in fields_map.get("achievements") or [] if v],
                "tech_stack": [],
                "evidence": evidence,
            }
            for key, field in (("company", "company"), ("role", "role")):
                for q in quote_map.get(key, [])[:1]:
                    _add_field_ev(evidence, field, q, sid)
            for key, field in (
                ("responsibilities", "responsibilities"),
                ("achievements", "achievements"),
            ):
                for q in quote_map.get(key, []):
                    _add_field_ev(evidence, field, q, sid)
            for q in quote_map.get("tech_stack", []):
                _add_field_ev(evidence, "tech_stack", q, sid)
                for token in _split_items(" ".join(fields_map.get("tech_stack") or [])):
                    if token and token not in item["tech_stack"]:
                        item["tech_stack"].append(token)
        # 证据 v2：把长句拆成逐字子句，补充技术栈/职责/量化成果的独立证据；
        # 并尽量从文本中抽取岗位关键词作为 role（不伪造，必须能在原文逐字定位）。
        if not item.get("role"):
            for raw_line in block:
                for kw in (
                    "后端开发",
                    "前端开发",
                    "全栈开发",
                    "算法工程师",
                    "软件工程师",
                    "开发工程师",
                    "测试工程师",
                    "数据工程师",
                    "运维工程师",
                    "架构师",
                    "产品经理",
                    "项目经理",
                    "数据分析师",
                ):
                    if kw in raw_line:
                        item["role"] = kw
                        _add_field_ev(evidence, "role", kw, sid)
                        break
                if item.get("role"):
                    break
        for raw_line in block:
            if _split_kv(raw_line) is not None:
                continue
            for part in re.split(r"[，,；;。]", raw_line):
                clause = part.strip()
                if len(clause) < 2:
                    continue
                if QUANT_RE.search(clause):
                    _add_field_ev(evidence, "achievements", clause, sid)
                elif re.search(
                    r"(使用|采用|基于|技术|Python|Java|Go|SQL|Redis|Kafka|Docker|FastAPI|PostgreSQL|MySQL|React|Vue)",
                    clause,
                ):
                    _add_field_ev(evidence, "tech_stack", clause, sid)
                else:
                    _add_field_ev(evidence, "responsibilities", clause, sid)
        if not any(
            [
                item.get("company") or item.get("name"),
                item.get("role"),
                item.get("start"),
                item.get("end"),
                item.get("background"),
                item.get("responsibilities"),
                item.get("achievements"),
                item.get("tech_stack"),
                item.get("links"),
            ]
        ):
            continue
        items.append(item)
    return {"present": bool(items), "items": items}


def _extract_skills(section: dict[str, Any]) -> dict[str, Any]:
    sid = section["section_id"]
    lines = _extract_clean_lines(section["text_redacted"], section["label"])
    groups: list[dict[str, Any]] = []
    for line in lines:
        kv = _split_kv(line)
        if kv is not None:
            category, value = kv
            items = _split_items(value)
            quote = line
        else:
            category = "专业技能"
            value = _BULLET_RE.sub("", line).strip()
            items = _split_items(value) or [value]
            quote = line
        items = [i for i in items if i]
        if not items:
            continue
        evidence = []
        if category:
            _add_field_ev(evidence, "category", quote, sid)
        _add_field_ev(evidence, "items", quote, sid)
        groups.append({"category": category, "items": items, "evidence": evidence})
    return {"present": bool(groups), "groups": groups}


def _extract_open_source(section: dict[str, Any]) -> dict[str, Any]:
    sid = section["section_id"]
    lines = _extract_clean_lines(section["text_redacted"], section["label"])
    if not lines:
        return {"present": False, "items": []}
    raw_blocks: list[list[str]] = []
    cur: list[str] = []
    for raw in section["text_redacted"].splitlines():
        line = raw.strip()
        if not line:
            if cur:
                raw_blocks.append(cur)
                cur = []
            continue
        if line.startswith("#") or (section["label"].strip() and line == section["label"].strip()):
            continue
        cur.append(line)
    if cur:
        raw_blocks.append(cur)
    items: list[dict[str, Any]] = []
    for block in raw_blocks:
        name = ""
        url = ""
        desc_parts: list[str] = []
        evidence: list[dict[str, Any]] = []
        for idx, line in enumerate(block):
            kv = _split_kv(line)
            key = kv[0] if kv else ""
            value = kv[1] if kv else _BULLET_RE.sub("", line).strip()
            m_url = _URL_RE.search(line)
            if key in ("名称", "项目", "仓库", "name") and value:
                name = value
                _add_field_ev(evidence, "name", line, sid)
            elif m_url and not url:
                url = m_url.group(0)
                _add_field_ev(evidence, "url", line, sid)
                if not name and idx == 0:
                    stripped = _URL_RE.sub("", _BULLET_RE.sub("", line)).strip(" -:：")
                    if stripped:
                        name = stripped
                        _add_field_ev(evidence, "name", line, sid)
            elif idx == 0 and not name:
                name = value
                _add_field_ev(evidence, "name", line, sid)
            else:
                desc_parts.append(value)
                _add_field_ev(evidence, "description", line, sid)
        if not (name or url or desc_parts):
            continue
        items.append(
            {
                "name": name,
                "url": url,
                "description": " ".join(desc_parts).strip(),
                "evidence": evidence,
            }
        )
    return {"present": bool(items), "items": items}


def _extract_publications_patents(
    sections: list[dict[str, Any]]
) -> tuple[dict[str, Any], dict[str, Any]]:
    pubs: list[dict[str, Any]] = []
    patents: list[dict[str, Any]] = []
    for section in sections:
        label = f"{section['label']} {section['category']}".lower()
        default_patent = ("专利" in label) or ("patent" in label)
        for line in _extract_clean_lines(section["text_redacted"], section["label"]):
            lower = line.lower()
            is_patent = default_patent or ("专利" in line) or ("patent" in lower)
            if is_patent and ("论文" in line or "publication" in lower) and not ("专利" in line or "patent" in lower):
                is_patent = False
            sid = section["section_id"]
            year_m = _YEAR_RE.search(line)
            year = year_m.group(0) if year_m else ""
            venue = ""
            venue_m = re.search(r"《([^》]+)》", line)
            if venue_m:
                venue = venue_m.group(1)
            authors: list[str] = []
            author_m = re.search(r"(?:作者|authors)[:：]\s*([^;；|]+)", line, re.IGNORECASE)
            if author_m:
                authors = _split_items(author_m.group(1))
            title = _BULLET_RE.sub("", line).strip()
            title = re.sub(r"^(?:论文|专利|publication|patent)[:：]\s*", "", title, flags=re.IGNORECASE)
            if not title:
                continue
            evidence: list[dict[str, Any]] = []
            _add_field_ev(evidence, "title", line, sid)
            if venue:
                _add_field_ev(evidence, "venue", line, sid)
            if year:
                _add_field_ev(evidence, "year", line, sid)
            if authors:
                _add_field_ev(evidence, "authors", line, sid)
            item = {"title": title, "venue": venue, "authors": authors, "year": year, "evidence": evidence}
            (patents if is_patent else pubs).append(item)
    return (
        {"present": bool(pubs), "items": pubs},
        {"present": bool(patents), "items": patents},
    )


def _extract_awards_certifications(
    sections: list[dict[str, Any]]
) -> tuple[dict[str, Any], dict[str, Any]]:
    awards: list[dict[str, Any]] = []
    certs: list[dict[str, Any]] = []
    for section in sections:
        label = f"{section['label']} {section['category']}".lower()
        default_cert = ("证书" in label) or ("认证" in label) or ("certification" in label)
        for line in _extract_clean_lines(section["text_redacted"], section["label"]):
            lower = line.lower()
            is_cert = default_cert or any(
                token in lower for token in ("证书", "认证", "资质", "cet", "英语六级", "英语四级", "计算机等级")
            )
            if "获奖" in line or "奖项" in line or "奖学金" in line:
                is_cert = False
            sid = section["section_id"]
            year_m = _YEAR_RE.search(line)
            year = year_m.group(0) if year_m else ""
            name = _BULLET_RE.sub("", line).strip()
            name = re.sub(r"^(?:获奖|奖项|证书|认证|资质)[:：]\s*", "", name).strip()
            if not name:
                continue
            evidence: list[dict[str, Any]] = []
            _add_field_ev(evidence, "name", line, sid)
            if year:
                _add_field_ev(evidence, "year", line, sid)
            item = {"name": name, "issuer": "", "year": year, "evidence": evidence}
            (certs if is_cert else awards).append(item)
    return (
        {"present": bool(awards), "items": awards},
        {"present": bool(certs), "items": certs},
    )


def _extract_self_eval(section: dict[str, Any]) -> dict[str, Any]:
    sid = section["section_id"]
    lines = _extract_clean_lines(section["text_redacted"], section["label"])
    if not lines:
        return {"present": False, "text": "", "evidence": []}
    text = "\n".join(lines)
    evidence: list[dict[str, Any]] = []
    for line in lines[:10]:
        _add_field_ev(evidence, "text", line, sid)
    return {"present": True, "text": text, "evidence": evidence}


def _resume_extract(inp: dict[str, Any]) -> dict[str, Any]:
    """按输入 sections 确定性生成 resume-template-v1 JSON（不固定吐常量；支持负例标记）。"""
    sections = _extract_sections(inp)
    all_text = "\n".join(sec["text_redacted"] for sec in sections)
    markers = {m for m in MOCK_NEG_EXTRACT_MARKERS if m in all_text}

    by_category: dict[str, list[dict[str, Any]]] = {}
    for sec in sections:
        by_category.setdefault(sec["category"], []).append(sec)

    def _first_section(slot: str) -> dict[str, Any] | None:
        items = by_category.get(_EXTRACT_SLOT_CATEGORIES[slot]) or []
        return items[0] if items else None

    empty_slot: dict[str, dict[str, Any]] = {
        "basic_info": {"present": False, "items": []},
        "education": {"present": False, "items": []},
        "work_experience": {"present": False, "items": []},
        "project_experience": {"present": False, "items": []},
        "skills": {"present": False, "groups": []},
        "open_source": {"present": False, "items": []},
        "publications": {"present": False, "items": []},
        "patents": {"present": False, "items": []},
        "awards": {"present": False, "items": []},
        "certifications": {"present": False, "items": []},
        "self_evaluation": {"present": False, "text": "", "evidence": []},
    }
    bundle: dict[str, Any] = {
        "schema_version": "resume-evidence-v1",
        "template_version": "resume-template-v1",
        **empty_slot,
    }
    if (sec := _first_section("basic_info")) is not None:
        bundle["basic_info"] = _extract_basic(sec)
    if (sec := _first_section("education")) is not None:
        bundle["education"] = _extract_education(sec)
    if (sec := _first_section("work_experience")) is not None:
        bundle["work_experience"] = _extract_experience(sec, project=False)
    if (sec := _first_section("project_experience")) is not None:
        bundle["project_experience"] = _extract_experience(sec, project=True)
    if (sec := _first_section("skills")) is not None:
        bundle["skills"] = _extract_skills(sec)
    if (sec := _first_section("open_source")) is not None:
        bundle["open_source"] = _extract_open_source(sec)
    pub_sections = by_category.get("publications_patents") or []
    if pub_sections:
        bundle["publications"], bundle["patents"] = _extract_publications_patents(pub_sections)
    award_sections = by_category.get("awards_certifications") or []
    if award_sections:
        bundle["awards"], bundle["certifications"] = _extract_awards_certifications(award_sections)
    if (sec := _first_section("self_evaluation")) is not None:
        bundle["self_evaluation"] = _extract_self_eval(sec)

    # 语言识别：任一段章节含 CJK 视为中文
    has_cjk = bool(re.search(r"[\u4e00-\u9fff]", all_text))
    missing_slots = [
        slot
        for slot in (
            "basic_info",
            "education",
            "work_experience",
            "project_experience",
            "skills",
            "open_source",
            "publications",
            "patents",
            "awards",
            "certifications",
            "self_evaluation",
        )
        if not by_category.get(_EXTRACT_SLOT_CATEGORIES[slot])
    ]
    bundle["extra_sections"] = []
    bundle["extraction_meta"] = {
        "language": "zh-CN" if has_cjk else "en",
        "missing_sections": missing_slots,
        "warnings": [],
        "confidence": 0.8,
    }

    # ---- 负例构造（只用于测试校验链路，正常简历不会触发） ----
    if "MOCK_NEG_EXTRACT_BAD_SCHEMA" in markers:
        bundle["job_fit"] = {"score": 99}  # 未知顶层键 → 领域模型 extra=forbid 拒绝
    if "MOCK_NEG_EXTRACT_MISSING_SLOT" in markers:
        bundle.pop("skills", None)
    if "MOCK_NEG_EXTRACT_EXTRA_SECTIONS" in markers:
        bundle["extra_sections"] = [
            {"label": "注入章节", "text": "LLM 自造未归类章节", "section_id": sections[0]["section_id"] if sections else "sec-xx"}
        ]
    if "MOCK_NEG_EXTRACT_BAD_FIELD" in markers:
        for slot in ("education", "work_experience", "project_experience", "skills", "open_source", "self_evaluation"):
            obj = bundle.get(slot)
            if not isinstance(obj, dict):
                continue
            ev_lists: list[list[dict[str, Any]]] = []
            if slot == "self_evaluation":
                ev_lists.append(obj.get("evidence") or [])
            elif slot == "skills":
                ev_lists.extend([g.get("evidence") or [] for g in obj.get("groups") or [] if isinstance(g, dict)])
            else:
                ev_lists.extend([it.get("evidence") or [] for it in obj.get("items") or [] if isinstance(it, dict)])
            done = False
            for ev_list in ev_lists:
                if ev_list:
                    ev_list[0]["field"] = "not_allowed_field"
                    done = True
                    break
            if done:
                break
    if "MOCK_NEG_EXTRACT_BAD_QUOTE" in markers:
        done = False
        for slot in ("education", "work_experience", "project_experience", "skills", "open_source", "self_evaluation"):
            obj = bundle.get(slot)
            if not isinstance(obj, dict):
                continue
            if slot == "self_evaluation" and obj.get("evidence"):
                obj["evidence"][0]["quote"] = "完全不存在的量子推荐经历"
                done = True
            elif slot == "skills" and obj.get("groups") and obj["groups"][0].get("evidence"):
                obj["groups"][0]["evidence"][0]["quote"] = "完全不存在的量子推荐经历"
                done = True
            elif obj.get("items") and obj["items"][0].get("evidence"):
                obj["items"][0]["evidence"][0]["quote"] = "完全不存在的量子推荐经历"
                done = True
            if done:
                break
    if "MOCK_NEG_EXTRACT_CROSS_SECTION" in markers:
        # 将首条证据指向一个不同的现有 section_id（引文不跨节 → 回验必须丢弃）
        other_id = next(
            (s["section_id"] for s in sections if s["section_id"] != (sections[0]["section_id"] if sections else "")),
            "sec-cross-missing",
        )
        target_id = sections[0]["section_id"] if sections else "sec-cross-missing"
        done = False
        for slot in ("education", "work_experience", "project_experience", "skills", "open_source", "self_evaluation"):
            obj = bundle.get(slot)
            if not isinstance(obj, dict):
                continue
            if slot == "self_evaluation" and obj.get("evidence"):
                obj["evidence"][0]["section_id"] = other_id
                obj["evidence"][0]["quote"] = obj["evidence"][0]["quote"]
                done = True
            elif slot == "skills" and obj.get("groups") and obj["groups"][0].get("evidence"):
                obj["groups"][0]["evidence"][0]["section_id"] = other_id
                done = True
            elif obj.get("items") and obj["items"][0].get("evidence"):
                obj["items"][0]["evidence"][0]["section_id"] = other_id
                done = True
            if done:
                break
        _ = target_id
    return bundle


def respond(purpose: str, inp: dict[str, Any]) -> dict[str, Any]:
    if purpose == "resume_extract":
        return _resume_extract(inp)
    if purpose == "extract_profile":
        return _extract_profile(inp)
    if purpose == "match_scores":
        if isinstance(inp.get("evidence_catalog"), list) and isinstance(
            inp.get("dimension_rules"), list
        ):
            return {"dimensions": _score_dimensions_v2(inp)}
        return {"dimensions": _score_dimensions(inp)}
    if purpose == "repair_evidence":
        if isinstance(inp.get("evidence_catalog"), list):
            return _repair_evidence_v2(inp)
        wanted = {str(m.get("id")) for m in (inp.get("misses") or []) if isinstance(m, dict)}
        dims = _score_dimensions(inp)
        return {"dimensions": [d for d in dims if d["id"] in wanted]}
    if purpose == "evidence_audit":
        return _evidence_audit_mock(inp)
    if purpose == "blue_team_review":
        return _blue_team_review(inp)
    if purpose in ("draft_questions", "supplement_questions"):
        return {"questions": _build_questions(inp)}
    if purpose == "interview_analyze_answer":
        return _interview_analyze(inp)
    if purpose == "interview_plan_turn":
        return _interview_plan(inp)
    if purpose == "interview_compose_reply":
        return _interview_compose(inp)
    if purpose == "interview_answer_evaluate":
        return _interview_evaluate(inp)
    raise ValueError(f"MockProvider 不支持的 purpose: {purpose!r}")
