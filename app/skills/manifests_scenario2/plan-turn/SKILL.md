# plan-turn（规划下一动作）

## 用途
根据本轮回答分析、题序与追问预算，在动作白名单（`allowed_actions`）内规划下一动作：`ask_new` / `follow_up` / `probe_evidence` / `challenge_contradiction` / `transition_phase` / `end_interview`。

## 边界（人设选项 A）
- 判断类 Skill：**不读人设**，表达风格由 `compose-reply` 负责。
- 本 Skill 不做最终合法性裁决：动作白名单、追问预算（`follow_up_per_question_max`）、题序与结束条件由 `InterviewGraph` 的确定性 `validate_turn_plan` 节点复核；非法计划进入 `fallback_plan`。
- 模板：`prompts/interview_turn_plan.jinja2`（`interview_turn_plan@v0.1`）。

## 输入
`interview_id`、`turn_no`、`current_question_id`、`current_question`、`question_index`、`total_questions`、`remaining_questions`、`follow_up_count`、`follow_up_per_question_max`、`total_turns_max`、`allowed_actions`、`analysis`；可选 `coverage`、`must_have`、`memory_facts`、`llm_redacted_text`。

## 输出
`action`、`question_id`（可为 null）、`rationale`、`focus`、`fallback_action`。
