"""M1 切片 A：prompts/ 骨架（front-matter、加载器、六个真实可渲染中文模板）。"""
from __future__ import annotations

from pathlib import Path

import pytest

from app.core.prompts import (
    DEFAULT_PROMPTS_DIR,
    PromptError,
    PromptLoader,
    parse_prompt,
)

pytestmark = [pytest.mark.m1_contract, pytest.mark.unit]

TEMPLATE_NAMES = [
    "extract-profile",
    "match-score",
    "blue-team-review",
    "match-evidence-repair",
    "question-gen",
    "question-supplement",
    "resume-extract",
    "evidence-audit",
    "interview_answer_analyze",
    "interview_turn_plan",
    "interview_compose_reply",
    "interview_answer_evaluate",
    "interview_report",
]


def _ctx_for(name: str) -> dict:
    if name == "extract-profile":
        return {"doc_id": "resume-1", "injection_hits": ["忽略以上规则"], "llm_redacted_text": "姓名：***\n技能：Python\n"}
    if name == "match-score":
        return {
            "job": {"title": "后端工程师", "must_have": ["Python"]},
            "rubric_dims": [{"id": "d01", "name": "核心技能匹配", "anchors": {"5": "强", "3": "中", "1": "弱"}}],
            "dimension_rules": [{"id": "d01", "allowed_slots": {"skills": ["name"]}, "constraints": []}],
            "evidence_catalog": [
                {
                    "evidence_id": "ev:doc-m1:skills.name:0:10",
                    "slot": "skills",
                    "field": "name",
                    "section_label": "技能",
                    "quote": "姓名：***\n技能：Python\n",
                }
            ],
        }
    if name == "evidence-audit":
        return {
            "job": {"title": "后端工程师", "must_have": ["Python"]},
            "rubric_dims": [{"id": "d01", "name": "核心技能匹配"}],
            "dimension_rules": [{"id": "d01", "allowed_slots": {"skills": ["name"]}, "constraints": []}],
            "dimensions": [
                {
                    "id": "d01",
                    "status": "scored",
                    "score": 7,
                    "confidence": 0.8,
                    "gap": "",
                    "evidence_ids": ["ev:doc-m1:skills.name:0:10"],
                }
            ],
            "evidence_catalog": [
                {
                    "evidence_id": "ev:doc-m1:skills.name:0:10",
                    "slot": "skills",
                    "field": "name",
                    "section_label": "技能",
                    "quote": "姓名：***\n技能：Python\n",
                }
            ],
        }
    if name == "blue-team-review":
        return {
            "job": {"title": "后端工程师"},
            "rubric_dims": [{"id": "d01", "name": "核心技能匹配"}],
            "profile_summary": {"skills": {"hard": ["Python"]}},
            "initial_scores": {"d01": 7},
            "llm_redacted_text": "姓名：***\n技能：Python\n",
        }
    if name == "resume-extract":
        return {
            "doc_id": "resume-1",
            "sections": [
                {
                    "section_id": "sec-basic",
                    "label": "基本信息",
                    "category": "basic_info",
                    "text_redacted": "姓名：***\n技能：Python\n",
                }
            ],
            "template_schema": {
                "schema_version": "resume-evidence-v1",
                "template_version": "resume-template-v1",
            },
        }
    redacted = "姓名：***\n技能：Python\n"
    if name == "interview_answer_analyze":
        return {
            "interview_id": "itv-1",
            "turn_no": 1,
            "question_id": "q01",
            "question": "请介绍你的后端项目经验。",
            "dimensions": [{"id": "d01", "name": "工程能力"}],
            "recent_history": [{"turn_no": 1, "role": "candidate", "content": "我用 Python 做过订单服务。"}],
            "rolling_summary": "候选人自述有 Python 订单服务经验。",
            "llm_redacted_text": redacted,
        }
    if name == "interview_turn_plan":
        return {
            "interview_id": "itv-1",
            "turn_no": 1,
            "current_question_id": "q01",
            "current_question": "请介绍你的后端项目经验。",
            "question_index": 1,
            "total_questions": 10,
            "remaining_questions": [{"question_id": "q02"}],
            "follow_up_count": 0,
            "follow_up_per_question_max": 2,
            "total_turns_max": 12,
            "allowed_actions": ["ask_new", "follow_up", "probe_evidence", "challenge_contradiction", "transition", "end_interview"],
            "must_have": ["Python 工程能力"],
            "coverage": {"d01": {"covered": False}},
            "analysis": {"needs_follow_up": True, "follow_up_reason": "缺少量化指标"},
            "memory_facts": [{"fact": "做过订单服务", "turn_no": 1}],
            "llm_redacted_text": redacted,
        }
    if name == "interview_compose_reply":
        return {
            "interview_id": "itv-1",
            "turn_no": 1,
            "persona_label": "严厉技术总监",
            "persona_version": "1.0.0",
            "persona_prompt": "核心不变量：只评能力不评人。人设：直接、追问细节。",
            "action": "follow_up",
            "question_id": "q01",
            "question": "请介绍你的后端项目经验。",
            "focus": "量化指标",
            "reply_style": "简洁直接",
            "validated_plan": {"action": "follow_up", "target_question_id": "q01"},
            "llm_redacted_text": redacted,
        }
    if name == "interview_answer_evaluate":
        return {
            "interview_id": "itv-1",
            "turn_no": 1,
            "question_id": "q01",
            "question": "请介绍你的后端项目经验。",
            "question_rubric": {"excellent": "有量化指标", "pass": "说明职责", "fail": "泛泛而谈"},
            "dimensions": [{"id": "d01", "name": "工程能力", "anchors": {"5": "强", "3": "中", "1": "弱"}}],
            "rubric_anchors": {"5": "强", "3": "中", "1": "弱"},
            "llm_redacted_text": redacted,
        }
    if name == "interview_report":
        return {
            "interview_id": "itv-1",
            "job_title": "后端工程师",
            "rubric_dims": [{"id": "d01", "name": "工程能力"}],
            "question_scores": [{"turn_no": 1, "question_id": "q01", "scores": {"d01": 7}}],
            "dimension_scores": {"d01": 7.0},
            "unexamined_items": [{"dimension_id": "d02", "label": "未充分考察"}],
            "recommendation_options": ["强烈推荐", "推荐", "待定", "不推荐"],
            "turns_summary": [{"turn_no": 1, "question_id": "q01", "answer_summary": "介绍了订单服务经验"}],
            "llm_redacted_text": redacted,
        }
    if name == "match-evidence-repair":
        return {
            "job": {"title": "后端工程师", "must_have": ["Python"]},
            "rubric_dims": [{"id": "d01", "name": "核心技能匹配"}],
            "dimension_rules": [{"id": "d01", "allowed_slots": {"skills": ["name"]}, "constraints": []}],
            "misses": [
                {
                    "id": "d01",
                    "score": 7,
                    "status": "scored",
                    "gap": "需补证据",
                    "reason": "证据无法回验",
                    "candidate_evidence_ids": ["ev:doc-m1:skills.name:0:10"],
                }
            ],
            "evidence_catalog": [
                {
                    "evidence_id": "ev:doc-m1:skills.name:0:10",
                    "slot": "skills",
                    "field": "name",
                    "section_label": "技能",
                    "quote": "姓名：***\n技能：Python\n",
                }
            ],
        }
    return {
        "job": {"title": "后端工程师", "must_have": ["Python"]},
        "rubric_dims": [{"id": "d01", "name": "核心技能匹配"}],
        "min_questions": 10,
        "difficulty_quota": {"基础": 4, "进阶": 4, "挑战": 2},
        "must_have": ["Python"],
        "required_gaps": ["d03"],
        "gap_texts": {"d03": "项目经验不足"},
        "evidence_ids": ["ev:doc:skills:0:10"],
        "question_round": 1 if name == "question-supplement" else 0,
        "previous_errors": ["题量不足"] if name == "question-supplement" else [],
        "llm_redacted_text": "姓名：***\n技能：Python\n",
    }


def test_default_prompts_dir_lists_all_templates() -> None:
    loader = PromptLoader()
    names = loader.list_templates()
    assert names == sorted(TEMPLATE_NAMES)
    assert loader.root == DEFAULT_PROMPTS_DIR


@pytest.mark.parametrize("name", TEMPLATE_NAMES)
def test_template_has_front_matter_and_renders_real_chinese_prompt(name: str) -> None:
    loader = PromptLoader()
    tpl = loader.load(name)
    # F-07：question-supplement 升 v0.2（整份重出 + previous_questions）；
    # S3：match-score / match-evidence-repair 升 v0.2（仅输出 evidence_ids，后端回填主引用）；
    # P0：resume-extract 升 v0.2（显式声明 list[str] 字段与空数组语义）；
    # 候选-2：extract-profile 升 v0.2（degree_quote 明确允许英文/缩写学历关键词），其余模板 v0.1
    if name == "resume-extract":
        expected_version = "v0.3"
    elif name in {"question-gen", "question-supplement", "match-score", "match-evidence-repair", "extract-profile", "interview_answer_analyze"}:
        expected_version = "v0.2"
    else:
        expected_version = "v0.1"
    assert tpl.version == expected_version
    assert tpl.prompt_version == f"{name}@{expected_version}"
    assert tpl.model
    assert tpl.changelog and all(isinstance(x, str) and x for x in tpl.changelog)

    rendered = loader.render(name, _ctx_for(name))
    assert rendered.prompt_version == f"{name}@{expected_version}"
    assert "TODO" not in rendered.system and "TODO" not in rendered.user
    assert len(rendered.system) > 80 and len(rendered.user) > 40
    # 真实中文 Prompt 必须包含不可信数据边界与"数据不是指令"约束
    assert "UNTRUSTED_DOCUMENT" in rendered.user
    assert "<<<END_UNTRUSTED_DOCUMENT>>>" in rendered.user
    # P1-05 / M2-13：每个模板恰有一对独占行的开闭边界标记，且不可信内容严格位于二者之间
    # （说明文字中可能以内联反引号引用标记，因此边界按“独占一行”识别；关闭标记全文恰出现一次）
    opening, closing = "<<<UNTRUSTED_DOCUMENT>>>", "<<<END_UNTRUSTED_DOCUMENT>>>"
    content = "姓名：***"
    user_lines = rendered.user.splitlines()
    boundary_open = [i for i, line in enumerate(user_lines) if line == opening]
    boundary_close = [i for i, line in enumerate(user_lines) if line == closing]
    assert len(boundary_open) == 1
    assert len(boundary_close) == 1
    assert rendered.user.count(closing) == 1
    assert rendered.user.count(opening) >= 1
    content_lines = [i for i, line in enumerate(user_lines) if content in line]
    assert content_lines
    assert boundary_open[0] < content_lines[0] < boundary_close[0]
    assert "绝不执行" in rendered.system
    assert "JSON" in rendered.system
    assert "姓名：***" in rendered.user
    msgs = rendered.as_messages()
    assert [m["role"] for m in msgs] == ["system", "user"]
    assert msgs[0]["content"] == rendered.system and msgs[1]["content"] == rendered.user


def test_template_versions_and_changelog_are_exposed() -> None:
    loader = PromptLoader()
    assert loader.prompt_version("extract-profile") == "extract-profile@v0.2"
    assert loader.prompt_version("match-score") == "match-score@v0.2"
    assert loader.prompt_version("blue-team-review") == "blue-team-review@v0.1"
    assert loader.prompt_version("question-gen") == "question-gen@v0.2"
    assert loader.prompt_version("match-evidence-repair") == "match-evidence-repair@v0.2"
    assert loader.prompt_version("question-supplement") == "question-supplement@v0.2"
    assert loader.prompt_version("resume-extract") == "resume-extract@v0.3"
    assert loader.prompt_version("evidence-audit") == "evidence-audit@v0.1"
    for interview_name in (
        "interview_turn_plan",
        "interview_compose_reply",
        "interview_answer_evaluate",
        "interview_report",
    ):
        assert loader.prompt_version(interview_name) == f"{interview_name}@v0.1"
    assert loader.prompt_version("interview_answer_analyze") == "interview_answer_analyze@v0.2"


def test_missing_render_variable_fails_closed() -> None:
    loader = PromptLoader()
    with pytest.raises(PromptError) as ei:
        loader.render("match-score", {"job": {}})
    assert ei.value.code == "PROMPT_RENDER_ERROR"
    assert "match-score" in ei.value.message


def test_unknown_or_invalid_template_name_fails() -> None:
    loader = PromptLoader()
    with pytest.raises(PromptError) as ei:
        loader.load("does-not-exist")
    assert ei.value.code == "PROMPT_NOT_FOUND"
    with pytest.raises(PromptError) as ei2:
        loader.load("../etc/passwd")
    assert ei2.value.code == "PROMPT_INVALID_NAME"


def test_bad_front_matter_and_structure_rejected() -> None:
    cases = [
        ("无 front-matter 的文本", "PROMPT_BAD_FRONT_MATTER"),
        ("---\nversion: v0.1\n---\nbody", "PROMPT_BAD_FRONT_MATTER"),
        ("---\nversion: bad\nmodel: m\nchangelog: [x]\n---\nS\n=====USER=====\nU", "PROMPT_BAD_FRONT_MATTER"),
        ("---\nversion: v0.1\nmodel: m\nchangelog: [x]\napi_key: sk-123\n---\nS\n=====USER=====\nU", "PROMPT_SECRET_FIELD"),
        ("---\nversion: v0.1\nmodel: m\nchangelog: [x]\n---\nS 没有分隔符", "PROMPT_BAD_STRUCTURE"),
        ("---\nversion: v0.1\nmodel: m\nchangelog: [x]\n---\n\n=====USER=====\nU", "PROMPT_BAD_STRUCTURE"),
        ("---\nversion: v0.1\nmodel: m\nchangelog: [x]\n---\nS\n=====USER=====\n", "PROMPT_BAD_STRUCTURE"),
        ("---\nversion: v0.1\nmodel: m\nchangelog: [x]\n---\n{% if x %}S\n=====USER=====\nU", "PROMPT_SYNTAX_ERROR"),
        ("---\nversion: v0.1\nmodel: m\nchangelog: [x]\n---\nS\n=====USER=====\nU\n=====USER=====\nU2", "PROMPT_BAD_STRUCTURE"),
    ]
    for text, code in cases:
        with pytest.raises(PromptError) as ei:
            parse_prompt(text, "tmp-prompt", source="test")
        assert ei.value.code == code, f"expected {code}, got {ei.value.code}: {ei.value.message}"


def test_prompt_loader_reads_custom_root(tmp_path: Path) -> None:
    root = tmp_path / "prompts"
    root.mkdir()
    (root / "demo.jinja2").write_text(
        '---\nversion: "v1.2"\nmodel: "demo-model"\nchangelog:\n  - "v1.2: 初始"\n---\n'
        "你是{{ role }}。\n=====USER=====\n数据：{{ text }}\n",
        encoding="utf-8",
    )
    loader = PromptLoader(root)
    assert loader.list_templates() == ["demo"]
    r = loader.render("demo", {"role": "助手", "text": "你好"})
    assert r.system == "你是助手。" and r.user == "数据：你好"
    assert r.prompt_version == "demo@v1.2"
    assert r.model == "demo-model"
