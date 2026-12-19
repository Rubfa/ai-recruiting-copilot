# M2 窄复评报告（candidate-3：`m2-candidate-3` → `8b8166a`）

| 字段 | 内容 |
| --- | --- |
| 评审对象 | `m2-candidate-3` 附注标签（tag 对象 `019a2f0`）→ `8b8166af0594056a53db045d5cd76e2286ef41d0`（父 `91dd331`；HEAD == tag commit） |
| 评审依据 | `m2-acceptance-eval-plan-001.md` v1.1 §4.4/§5.2、`m2-acceptance-decisions-001.md` D-M2-06、`m2-review-002.md`、lead-2 严格口径裁决（P1-05 阻塞、P0-M2-35 暂记未通过、仅测试改动走候选-3） |
| 评审人 / 日期 | evaluator / 2026-12-20 |
| 评审范围 | 窄复评：候选-3 diff 边界审计、同一冻结 16 变异清单重跑、P0 矩阵 delta、全量/契约/覆盖率/文档不回归；不重复无关全量环境扫描 |
| 结论 | **通过（P0 阻塞 0）· P1-05 关闭 · 建议签收 M2 candidate-3 · 允许进入 M3** |

> [PUA-DIAGNOSIS] 问题是在候选-2 两条测试断言缺口下按严格口径补测后，候选-3 是否仅以测试改动实现 16/16 变异杀死且不引入回归；证据是 `git diff 91dd331..8b8166a` 仅 3 个测试文件 +48/-1、无生产文件改动，冻结 16 变异 `killed=16/survived=0/errors=0`，独立 full 471 passed、m0 322/m1 86/m2 63、coverage 7 目录行 86.98%/分支 72.67%、golden/docs PASS；下一步动作是仅落盘本报告并清理临时物；验收信号是 `P0-M2-35` 由未通过转通过、P1-05 关闭且工作树仅新增本报告。

## 1. 结论摘要与 P0 矩阵 delta

- 基线：`HEAD=8b8166af0594056a53db045d5cd76e2286ef41d0` = `m2-candidate-3^{commit}`；附注标签 `m2-candidate-3`（tag 对象 `019a2f0`）；旧标签 `m2-candidate-2`→`bda90c0`、`m2-candidate`→`9cbc448` 均未动；开评前 `git status --porcelain` 为空。
- 候选-3 diff 严格限定 3 个测试文件：`tests/test_m2_skills.py` +33 行（新增显式 `llm_redacted_text` 用例）、`tests/test_prompts_m1.py` +14 行（独占行开闭边界断言）、`tests/test_m2_config_bundle.py` 注释 7→8（+1/-1）；**生产代码 0 改动**，`git diff --check` rc0；无删除既有断言、无放宽断言、无 skip/xfail。
- **P0 矩阵**：36/36 通过。候选-2 在严格口径下唯一未通过项 `P0-M2-35` 本轮转 **通过（通过）**；其余 35 条保持通过（无回归，见 §4）。**P1-05 关闭**（M2-07、M2-13 均变为 KILLED）。

| P0 ID | 候选-2（严格口径） | 候选-3 | 变化依据 |
| --- | --- | --- | --- |
| P0-M2-02 | 通过 | 通过 | HEAD=tag=`8b8166a`；父 `91dd331`；工作树起始干净；`m2_contract` 收集 63 条 >0 |
| P0-M2-06 | 通过 | 通过 | full 471 passed（470+1 新增）；unit 391、m2 63；无退化/无 skip |
| P0-M2-35 | 未通过（14/16 KILLED，P1-05 阻塞） | **通过** | 同一冻结 16 变异 **16/16 KILLED**、errors=0；P1-05 关闭 |
| P0-M2-36 | 通过 | 通过 | `check_docs_consistency.py` PASS（6 份文档口径一致）；无 docs 改动 |

## 2. 冻结变异清单与重跑结果（分母 16，定义不缩水）

- 重建说明：按候选-2 冻结清单重建 `data/_eval/mut_m2.py`，在 `data/_eval/m2_frozen_c3`（工作树 240 个 tracked 文件字节级副本，保证 persona hash 与工作树一致）上逐条应用变异并仅运行对应杀死用例，随后恢复原文。分母与 16 条生产变异定义与冻结清单一致；M2-09/M2-13 匹配上下文限定为 `_evaluate_answer` 分支与独占行开标（避免误替换 analyze 分支/说明文字内联引用）。**M2-07 杀死用例采用候选-3 新增的 `test_analyze_explicit_llm_redacted_text_is_sent_to_llm_and_quote_maps_back`**（原用例仍不覆盖显式分支；新用例即 P1-05 补的断言）。
- 结果：`{"total": 16, "killed": 16, "survived": 0, "errors": 0, "seconds": 35.9}`（`data/_eval/mutation_m2_c3_results.json` / `.log`）。

| ID | 变异位置与定义（摘要） | 杀死用例（关键失败） | 结果 |
| --- | --- | --- | --- |
| M2-01 | `app/core/personas.py` 去除白名单成员判断 `or persona_id not in wl` | `test_unknown_persona_rejected`：报 `PERSONA_PACKAGE_MISSING` 而非 `PERSONA_UNKNOWN` | KILLED |
| M2-02 | `app/core/personas.py` 文件哈希篡改校验 `if actual != expected:`→`if False:` | `test_tampered_persona_file_rejected`：DID NOT RAISE | KILLED |
| M2-03 | `app/core/personas.py` manifest `status != "active"` 校验→`if False:` | `test_manifest_fields_and_whitelist_validated`：DID NOT RAISE | KILLED |
| M2-04 | `app/core/personas.py::persona_prompt_hash` 返回 `.prompt_hash[:16]` | `test_three_persona_packages_loaded_and_hashes_reproducible`：hash 截断断言失败 | KILLED |
| M2-05 | `app/core/personas.py` 装配 `persona.md` 参数→空串 | `test_three_persona_packages_loaded_and_hashes_reproducible`：装配 prompt 缺 persona | KILLED |
| M2-06 | `app/skills/scenario2.py::_reject_persona` `if leaked:`→`if False:` | `test_judgment_skills_never_receive_persona_in_requests`：DID NOT RAISE | KILLED |
| M2-07 | `app/skills/scenario2.py::_redacted_answer` 显式分支 `return raw`→`return answer` | `test_analyze_explicit_llm_redacted_text_is_sent_to_llm_and_quote_maps_back`：请求泄露原手机号 `13800138000`（line 416） | KILLED |
| M2-08 | `app/skills/scenario2.py::_locate_quote` 末尾 `return None`→`return quote` | `test_analyze_rejects_fabricated_quote`：伪造引用被接受 `ok=True` | KILLED |
| M2-09 | `app/skills/scenario2.py::_evaluate_answer` 回验 `if located is None:`→`if False:` | `test_evaluate_degrades_unverifiable_quote_to_unexamined`：返回 `SKILL_OUTPUT_SCHEMA_ERROR` | KILLED |
| M2-10 | `app/engine/interview_graph.py` 追问预算 `if fu_count + 1 > fu_max:`→`if False:` | `test_validate_plan_rejects_and_fallback`：非法计划被接受 `valid=True` | KILLED |
| M2-11 | `app/engine/interview_graph.py::_fallback_plan_for` 下一题 `questions[q_index+1]["id"]`→`questions[q_index]["id"]` | `test_validate_plan_rejects_and_fallback`：期望 q2 实得 q1 | KILLED |
| M2-12 | `app/engine/interview_graph.py::_final_report_with_runtime` `unexamined = [...]`→`[]` | `test_early_end_generates_report_with_unexamined`：`unexamined_items=[]` | KILLED |
| M2-13 | `prompts/interview_answer_analyze.jinja2` 删除 `<<<UNTRUSTED_DOCUMENT>>>` 独占开标行 | `test_template_has_front_matter_and_renders_real_chinese_prompt[interview_answer_analyze]`：`boundary_open` 长度 0（line 172） | KILLED |
| M2-14 | `app/core/runtime_cache.py::_persona_prompts_stale` 内层 `return True`→`return False` | `test_prompt_change_invalidates_cached_persona_bundle_l1_and_l2`：过期 Prompt 未触发失效 | KILLED |
| M2-15 | `app/api/app.py` SSE 重放 `if resume_turn == t and seq <= skip_seq:`→`if False:` | `test_interview_api_full_flow_sse_hr_and_report`：Last-Event-ID 重放断言失败（line 204） | KILLED |
| M2-16 | `app/engine/step_recorder.py` skill 摘要 `"prompt_hash"`→`""` | `test_full_flow_report_step_runs_and_idempotency`：step_runs hash 断言失败（line 393） | KILLED |

- 重点确认：**M2-07 已由候选-3 新用例在显式 `llm_redacted_text` 路径捕获原手机号泄露并 KILLED**（候选-2 为 SURVIVED）；**M2-13 已由独占行开闭边界断言使 `boundary_open=[]` 失败并 KILLED**（候选-2 因仅断言 `"UNTRUSTED_DOCUMENT" in rendered.user` 被 closing 标签满足而 SURVIVED）。
- 断言强度核对：新用例同时断言 `req.input_data["llm_redacted_text"] == explicit_redacted`、请求 blob 不含 `13800138000`、quote 按偏移回切原文含手机号与 `P99 延迟下降 60%`；Prompt 用例断言每个模板恰 1 个开标独占行、1 个闭标独占行、closing 全文恰出现 1 次、不可信内容行位于开闭之间（extract-profile 说明文字内联引用标记按独占行识别，非放宽）。

## 3. 回归与硬门槛（本轮独立实测）

| 项 | 结果 | 证据 |
| --- | --- | --- |
| 全量测试 | **471 passed, 1 warning in 113.38s**（rc0） | 独立进程 `pytest -o addopts="" -q`（`data/_eval/c3_reg.log`）；唯一 warning 为第三方 `fitz` FutureWarning |
| m0_contract | **322 passed, 149 deselected in 46.61s**（rc0） | 同日志；== 候选-2 基线，无退化 |
| m1_contract | **86 passed, 385 deselected in 17.87s**（rc0） | 同日志；>=81 基线 |
| m2_contract | **63 passed, 408 deselected in 50.08s**（rc0） | 同日志；62→63（+新增 M2-07 用例） |
| redis_cache | **9 passed in 0.54s**（rc0） | `pytest tests/test_redis_cache.py` |
| 覆盖率 | 471 passed 139.28s；**7 目录聚合行 86.98%（7734/8892）/分支 72.67%（2141/2946）** | 独立 `coverage run --branch --source=app/core,app/domain,app/services,app/engine,app/api,app/providers,app/skills -m pytest ...`；与候选-2 完全一致（生产代码未改）。六目录口径行 87.03%/分支 72.27%。分目录：core 85.07/70.47、domain 98.54/72.22、services 77.07/65.93、engine 90.36/75.34、api 90.12/74.38、providers 93.02/81.97、skills 86.64/74.53 |
| golden | `GOLDEN VALIDATION PASSED (strict=True): 3 JD / 36 resumes / categories 11/11 / injections=2 / pii_hits=0 / errors=0` | `scripts/validate_golden.py --strict` rc0 |
| 文档一致性 | `PASS: 6 份文档口径一致（禁止残留 0；冻结口径齐全；README 本地链接全部存在）` | `scripts/check_docs_consistency.py` rc0 |
| G-1 / 环境门 | Lead 门禁：18 表 / 212,992 bytes / reopen_ok=True / win32；候选-3 无生产代码改动 | 采信 Lead 门禁输出 + 本轮 full 471 回归；`uv sync --frozen`/`app.main --help`/manifest/中文注释/密钥扫描承继候选-2 结论（无生产/配置/Prompt 改动） |

- 时间/结果一致性：full 471 = 候选-2 470 + 1 新增用例；m2 63 = 62 + 1；unit 391 = 390 + 1（Lead 门禁 unit 391 16.32s、integration 75、e2e 18、redis 9，本轮抽样复跑 full/m0/m1/m2/redis/coverage/golden/docs 与之一致，无回归）。
- 测试资产评分：**91/100**（较候选-2 88 分 +3：边界极限 17→18、断言强度 12→13、变异 4→5；无红线否决）。

## 4. P1 / P2 / 未验收（沿用并更新）

### P1（剩余非阻塞）

| ID | 状态 | 说明 |
| --- | --- | --- |
| P1-01 | 已关闭 | README 口径候选-2 已收敛；候选-3 无 docs 改动，`check_docs_consistency.py` PASS |
| P1-02 | 遗留 | `app/services` 覆盖 77.07%/65.93%、`knowledge.py` 64.17%/44.57%、`personas.py` 82.49%/66.25%、`scenario2.py` 82.28%/65.73%（行升破 80、分支 <70）——候选-3 无生产改动，数字不变 |
| P1-03 | 遗留 | `config_store.py` config-sync 重复同步 changed=false 仍返回全量 12 个 invalidated keys（含 `bundle:scene1` 与全部 `bundle:persona:*`）；无陈旧风险但过失效——候选-3 无生产改动 |
| P1-04 | 遗留 | API 层把上游 LLM 错误 code/retryable 折叠为 `INTERVIEW_RUNTIME_ERROR`/false，且失败 step_runs 节点归属均记 `analyze_answer`——候选-3 无生产改动 |
| P1-05 | **已关闭** | 候选-3 补两条断言后 M2-07、M2-13 均 KILLED，16/16 KILLED；阻塞解除 |

### P2（观察，不阻塞）

- `# pragma: no cover` 6 处均防御性：`app/api/app.py:564,575`、`app/core/config_store.py:290`、`app/core/db.py:1013,1083,1330`。
- 全正向样例 `risks=[]`；风险字段结构已验但未独立构造非空风险路径（P0-M2-27 字段结构通过）。
- `prompts/interview_report.jinja2` 仍为预留模板并在 README:30 明示（不参与确定性终评）。
- CLI human cosmetic：`end_interview` 后仍打印“下一题：…”、HR 终局理由显示空/None；JSON/落库/退出码契约正确。
- `tests/test_m2_config_bundle.py:83` 注释已由 7→8 修正（候选-3 改动）。
- 正常 interrupt 的 step_runs 记 `error="interrupted"`（审计语义，非失败）；唯一测试 warning 为 `fitz` FutureWarning。
- 探针重建说明：本轮首次按旧脚本直接重建时 M2-09/M2-13 出现 `ERROR_APPLY count=2`（同一字面量在 analyze 分支/说明文字中重复），限定唯一匹配上下文后消除；属探针重建问题，非产品缺陷，不计入 16 变异分母。

## 5. 未验收清单（承继候选-2，不阻塞签收但不得宣称已验收）

- 未验收：真实 LLM 输出质量（`.env` 受保护，未读取/绕过）、真实 Milvus/MinIO 应用级全链路、真实 Redis 下完整 API 面试全流程、前端、飞书、`make eval`、生产部署/压测。
- P0-M2-24 独立 validator 直接注入探针、P0-M2-27 非空 risks 独立路径、P0-M2-14 候选-3 独立锁角变更探针：分别由仓库测试+变异（M2-10/11）、报告字段结构、候选-1 独立证据+候选-2/3 无生产改动及 full 回归覆盖；未另建独立探针，按未验收边界披露。
- 候选-3 仅测试/注释改动；无生产行为变更，Mock 证据不冒充真实质量。

## 6. 签收建议

- **建议签收 M2 candidate-3（`m2-candidate-3` → `8b8166a`），允许进入 M3**：P0 36/36 通过、P1-05 关闭、16 冻结变异 16/16 KILLED（errors=0）、full 471/m0 322/m1 86/m2 63/redis 9、覆盖 7 目录行 86.98%/分支 72.67%、golden/docs PASS，无回归。
- 边界：本轮仅写 `docs/reviews/m2-review-003.md`，未改代码/测试/配置/其他 docs，未 push、未改 tag；临时物（`data/_eval`、`.coverage`、根目录 `tmp*`）收尾清理，工作树最终仅 `?? docs/reviews/m2-review-003.md`。
