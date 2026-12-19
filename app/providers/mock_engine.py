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

QUANT_RE = re.compile(r"\d+(?:\.\d+)?\s*(?:%|％|倍|万|亿|ms|qps|tps|人|次|小时|天)", re.IGNORECASE)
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
# 分发
# --------------------------------------------------------------------------- #
def respond(purpose: str, inp: dict[str, Any]) -> dict[str, Any]:
    if purpose == "extract_profile":
        return _extract_profile(inp)
    if purpose == "match_scores":
        return {"dimensions": _score_dimensions(inp)}
    if purpose == "repair_evidence":
        wanted = {str(m.get("id")) for m in (inp.get("misses") or []) if isinstance(m, dict)}
        dims = _score_dimensions(inp)
        return {"dimensions": [d for d in dims if d["id"] in wanted]}
    if purpose == "blue_team_review":
        return _blue_team_review(inp)
    if purpose in ("draft_questions", "supplement_questions"):
        return {"questions": _build_questions(inp)}
    raise ValueError(f"MockProvider 不支持的 purpose: {purpose!r}")
