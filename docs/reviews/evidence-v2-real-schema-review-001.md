# 证据 v2 真实模式 P0 候选独立复评（review-001）

- 复评对象：`evidence-v2-real-schema-candidate-1` → `c6b63e7`（父 `fd02492`，`feat(evidence-v2): 真实模式 resume-extract list[str] 无损归一与错误脱敏 (P0)`）
- 复评者：evaluator-2（独立窄复评）
- 复评日期：2026-12-21
- 复评范围：`resume-extract` 的 `list[str]` 确定性归一、一次 schema 重试与错误脱敏、`evidence_meta`/`step_runs` 审计、前端错误展示与真实环境复测；不扩 scope，不改代码/测试/`.env`，不 push、不重打 tag。
- 结论：**变更请求** — P0=0 / P1=1 / P2=3。候选自身 P0 归一与脱敏目标通过门禁和探针，但真实 `.env` 用户简历复测**仍未进入 match-score**，停在 `needs_manual_education`；根因已定位（既有学历语义绑定不支持英文/缩写关键词）。

## 证据矩阵

| 验收项 | 验证方式 | 实际观察 | 结论 |
|---|---|---|---|
| 冻结模板未改 | 读取资产与 diff | `app/skills/assets/resume-template-v1.json` 未改，7557B，sha256 `559f4896…`；`field_types` 未写入资产 | 通过 |
| prompt v0.2、manifest v1.0.1 | diff/读取/manifest 探针 | prompt 7167B sha `75b79530…`；manifest `resume-extract@v0.2`、version 1.0.1、asset sha 与模板一致 | 通过 |
| list[str] 无损归一 | 独立探针 + 定向测试 | 单字符串→单元素、空串/空白/可选 null→[]；`skills.items` 保持必填非空（None/空串/单字符串均严格失败）；对象/数字/混合数组不转换不丢弃、strict 显式失败；输入不被修改、返回独立副本；`extraction_meta.missing_sections/warnings` 同规则 | 通过 |
| 仅 schema 错误重试 1 次 | 独立探针 + handler 测试 | 仅捕获 `RESUME_EVIDENCE_SCHEMA_INVALID`；`EXTRA_SECTIONS`/覆盖错误/`LLM_BAD_JSON` 不重试；成功重试 `tokens=333, retry_count=1`；二次失败 tokens 累加 303、显式错误 | 通过（失败路径无 `evidence_meta` 重试审计，见 P2-3） |
| 错误摘要无 PII/原文 | 探针 + 单元测试 | `ResumeEvidenceValidationError`／`sanitize_schema_feedback`／`summarize_run_error` 不回显 raw/PII，截断生效；step_runs 白名单无 quote/原文 | 通过（前缀白名单缺口见 P2-1） |
| `step_runs` 重试审计 | 读取实现 + 测试 | `resume-extract` 节点白名单包含 `retry_count/retry_error_code/retry_error_summary`；`evidence_meta` 有 `resume_evidence_meta` | 通过 |
| 前端错误展示/环境标识 | 静态契约测试 + diff | `screeningError.ts` 与三视图、`AppShell.vue` 真实/Mock 标识有更新；与后端映射有契约测试 | 通过（浏览器 E2E 本次未独立复跑，见“未验收”） |
| 独立门禁 | 自建干净 worktree（`core.autocrlf=false`，隔离 TMP/env，`LLM_MODE=mock` 仅用于测试） | compile rc0；collect 699；**full 699 passed, 1 warning in 209.27s**；targeted 82 passed；m0 322 passed；m1 88 passed；m2 63 passed；m3 11 passed；scene1 8 passed；golden strict PASS；check_docs PASS；diff-check rc0；干净 archive targeted 82 passed | 通过 |
| 测试诚实性/范围 | diff 审计 | 21 files +1369/-93；无 config/docs/README 以外文档/测试资产/`m0_contract.py`/`.env`/E2E 改动；`test_evidence_v2_p0.py` 16 用例，无 skip/xfail；既有测试改动为版本/技能计数/白名单适配，无删弱 | 通过 |
| 真实 `.env` 用户简历复测 | CLI 真实模式、隔离 `--data-dir`、`--decision 待定`，不读/不打印 `.env` 与 PII | `mode=real`、`ok=true`、`status=needs_manual_education`、`total=None`、`score_status=None`；step_runs 仅 `ingest_parse→extract_profile→hard_filter→needs_manual_education→persist_and_notify`；未到 match-score/resume-extract | **未通过（P1-1）** |
| 浏览器 E2E | 本次未独立运行 | Lead-2 参考门禁记录 10 passed；本次独立证据未覆盖浏览器 E2E | 未验收 |

## P1-1（阻塞真实用户验收）：英文/缩写学历关键词不被语义绑定识别，真实简历停在 `needs_manual_education`

- 复现：在真实 `.env` + 隔离数据目录运行同一份用户真实简历（PII 仅本地，不写入本报告/日志/提交），`extract_profile` 成功但仍转人工，未进入 `match_draft`。
- 根因证据（真实二次诊断调用，未修改简历）：
  - LLM 原始输出：`degree_level=硕士`，`degree_quote` 48 字符，逐字命中解析原文和脱敏视图；该引文是英文 `MSc ...` 学历行（无中文关键词）。
  - `app/skills/scenario1.py:284` `_DEGREE_KW_RANKS` 与 `:296` `_degree_quote_matches` 只识别中文关键词（博士/硕士/研究生/本科/学士/大专/专科/高中）；对 `degree_level=硕士` + 英文引文，`_degree_quote_matches=False`。
  - `:277` `_normalize_degree` 得到 master；`_build_verified_profile` 将不匹配的 degree 强制降为 `unknown` 并写入 `unverified_fields`；`hard_filter` 因 required=bachelor、actual=unknown 判 `needs_manual_education`。
  - 用户简历同时存在中文“本科/硕士”行，但模型选择英文 `MSc` 行是合理行为；这不是本次 P0 归一/脱敏逻辑的回归，而是既有 `extract-profile` 语义绑定对英文/缩写学历的系统性缺口。
- 影响：本次 P0 修复了同一简历先前的 schema 报错与错误脱敏，但用户真实复测仍无法产出 11 维评分/证据；真实验收标准“进入 match-score 并产出 11 维证据”未满足。
- 建议修复（最小范围）：在 `_DEGREE_KW_RANKS` 增加英文/缩写词及等级（如 `Bachelor`/`BSc`→本科，`Master`/`MSc`/`MA`→硕士，`PhD`/`Doctor`→博士，按实际别名表补齐），同步 prompt 中 `degree_quote` 的允许表述；补中英文/缩写引文、误匹配（如 `Master` 非学历场景）测试；重跑真实 `.env` 同份简历，确认进入 `match-score` 且 11 维/证据落库、无 PII 泄漏后再签收。若 lead 决定另开候选修复，本候选可视为“P0 目标完成、真实用户验收未闭环”。

## P2（非阻塞）

1. **P2-1 错误前缀未做白名单**：`app/core/error_summary.py:48 _safe_prefix` 接受任意 `[a-z][a-z0-9_]*:` 前缀；若上游错误以用户可控小写字符串加冒号开头，前缀会透出（原始消息/正文已掩码）。建议限制为后端已知代码前缀白名单或仅允许 `ERROR_HINTS`/固定映射。
2. **P2-2 README 正文计数陈旧**：README 当前状态块已写 699，但正文多处（如第 101、299、344 行）仍写“当前全量 674 passed”；属于文档口径漂移，不影响测试，但会误导验收阅读。
3. **P2-3 失败重试审计缺失**：成功路径把 `retry_count/retry_error_code/retry_error_summary` 写入 `evidence_meta`/step_runs；二次 schema 失败只保留错误码与累计 tokens，没有失败态重试审计（且无 `evidence_meta`）。若要求失败运行也可审计重试次数，需在错误结构/step_runs 补字段并补测试。
4. 另：`app/domain/resume_evidence.py:56` 注释仍称与模板 `field_types` 对齐，实际字段类型声明已改由 prompt/代码承载，属陈旧注释（P3）；浏览器 E2E 10 passed 为 Lead-2 参考门禁，本次未独立复跑。

## 未验收边界与清理

- 未验收：浏览器 E2E 独立复跑；真实简历进入 match-score 后的 11 维/证据落库（因 P1 未到达）；默认 `git archive`（`core.autocrlf=true`）下的 47 项既有 `PERSONA_TAMPERED` 基线（本候选未改 personas；干净 archive 82 定向通过）；真实 LLM 成本/稳定性/超时重试统计；S4 6–8 份人工 golden 与统计指标；S5。
- 临时物：`data/_eval_realschema_tmp/`（隔离 worktree、归档、真实简历副本、探针与日志）在复评完成后清理；未提交、未 push、未动旧 tag、未触碰用户 8000 服务、未读取/打印 `.env` 与简历 PII。
- 独立证据保留：门禁摘要与日志在清理前位于 `data/_eval_realschema_tmp/logs/`，探针 `probe_p0.py`（59/59 PASS）；报告仅新增本文件。
