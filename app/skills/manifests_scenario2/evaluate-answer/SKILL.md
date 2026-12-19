# evaluate-answer（逐维度评估回答）

## 用途
对本轮回答按题单维度逐项打分（0–10 或 null），给出 `quote` 引用、分数等级与 `unexamined_dimension_ids`，供实时评估与终评报告聚合。

## 边界（人设选项 A）
- 判断类 Skill：**不读人设**，同一题单同一回答在 3 个角色下评分一致。
- 每个维度的 `quote` 都由代码逐字回验；回验失败的维度确定性降级为 `score=null`、列入 `unexamined_dimension_ids`，不臆造分数。
- 输出必须恰好覆盖输入 `dimensions` 的全部 `id`（缺失/重复/未知维度 → `LLM_BAD_SCHEMA`）。
- 模板：`prompts/interview_answer_evaluate.jinja2`（`interview_answer_evaluate@v0.1`）。

## 输入
`interview_id`、`turn_no`、`question_id`、`question`、`answer`、`dimensions`；可选 `question_rubric`、`rubric_anchors`、`llm_redacted_text`（与 `answer` 等长）。

## 输出
`dimension_scores`（`dimension_id`/`score`/`level`/`quote`/`rationale`）、`communication`、`unexamined_dimension_ids`、`notes`。
