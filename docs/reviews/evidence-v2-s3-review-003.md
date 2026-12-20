# 证据 v2 · S3 修复候选-3 独立复评报告（review-003）

## 0. 复评对象与边界

| 项目 | 值 |
| --- | --- |
| 候选 tag | `evidence-v2-s3-candidate-3`（附注 tag 对象 `b4a0528039e41265bb6897703bd0ed930af35c37`） |
| 候选 commit | `080db4ac0c5aaee469a6a9908428e9ddcde22f16`（下称 `080db4a`） |
| 父提交 | `b7d6a80`（review-002 归档）；复评基线 `5914fcc`（S2 签收） |
| 历史 tag | `candidate-1` → `e49d34c`、`candidate-2` → `904915b` 均未动；既有 review-001/review-002 归档未改 |
| 候选变更 | 5 files, +746 / -28：`app/engine/graph.py`、`app/services/evidence_validation.py`、`app/skills/manifests/repair-evidence/manifest.json`、`app/skills/scenario1.py`、`tests/test_repair_candidate_whitelist.py`（7→18 个收集用例） |
| 工作树 | 无 tracked 改动；未提交的 `_gate_tmp/` 为既有测试临时物；`git diff --check b7d6a80 080db4a` rc=0；未 push、未改既有归档/文档 |
| 冻结基线 | M3 基线 `8e1d3be`、S1/S2 签收 tag 未动；S4/S5 未启动 |

本轮为**修复候选-3 窄复评**：核 P1-1「同句异 ID 抢占」三层防御、归一化边界与顺序修正、断言/范围、S3 其余门禁交叉复核；不重复扩张到 S3 全量功能首轮验收。

## 1. 结论

**通过（P0=0，P1=0，P2=3，均非阻塞）**

- **P1-1 原始 Steal 复现已关闭**：精确同句、不同 field 的 evidence_id 在 handler（`scenario1.py:805-821, 902-921`）、graph 装配（`graph.py:1044-1070, 1089-1156`）、共享校验（`evidence_validation.py:250-260, 339-350, 425-448`）三层均被拦截；独立引擎级复现中 d04 保持 `scored/5.0`、原 evidence_id、原 quote、total 59.6，repair 目标 d01 自行降级，`repair_calls=1`，alt 未进入任何维度/state/落库。
- 三层之外，修复验证顺序（非白名单维度先校验、输出与 miss 顺序还原）、无白名单旧行为、篡改字段还原、repair≤1、蓝军复用 bundle、evidence_spans 仅落 state 白名单、claimed_* 不泄漏到 LLM/step_runs 均通过独立探针与全量回归。
- 遗留 3 条 P2（均不阻塞签收）：既有归档 CRLF/PERSONA_TAMPERED 基线、既有 audit 仅 state/step_runs 的可见性口径、同句去重仅空白归一化的预存契约边界（见 §3）。建议 lead-2 在签收记录中明确 P2-3 边界，并允许进入 S4；若要求标点/大小写级同句去重，另立后续增量需求。

## 2. 候选-3 变更与 P1-1 修复核对

| 防御层 | 实现位置 | 独立核对结果 | 结论 |
| --- | --- | --- | --- |
| 公共归一化 | `app/services/evidence_validation.py:128` `normalize_quote_key` | 与旧 `_norm_quote` 相同：空白折叠；handler/graph/共享校验复用同一函数 | 通过（边界见 P2-3） |
| 第一层 handler 过滤 | `app/skills/scenario1.py:805-821, 902-921` | 可选 `claimed_evidence_ids`/`claimed_quotes` 仅接受 `list[str]`，按 catalog 归一化 quote 过滤候选；不进入 LLM 渲染/`input_data`/`misses`；仍还原 miss 原始 score/status/confidence/gap | 通过 |
| 第二层 graph 装配过滤 | `app/engine/graph.py:1044-1070, 1089-1156` | 从非 miss 维度收集已占用 ids/normalized quotes；有效候选剔除已占用；handler 被绕过时按 miss 输出顺序先到先得累计占用，无合法候选保留原 miss；输出维度还原原顺序 | 通过 |
| 第三层共享校验 | `app/services/evidence_validation.py:244-262, 339-350, 425-448` | 传 `allowed_evidence_ids_by_dim` 时白名单外维度先校验，repair 维度后校验并消耗候选；最终 miss 候选同时剔 `claimed_ids` 与 `claimed_quotes`；结果按原维度下标还原、misses 按 `_dim_index` 还原并清理内部键 | 通过 |
| 篡改字段/候选外 | `graph.py` + `scenario1.py:922-925` + 共享校验 | 独立探针：handler 返回篡改 score/status/conf/gap 被还原；candidate 外/重复/同句 alt 被过滤；空候选保留原 miss | 通过 |
| repair 上限与蓝军 | `graph.py` repair 节点 + `state`/`resume_evidence_bundle` | 探针 H4：repair 仅 1 次、返回未知 ID 后 d01 降级且 d04 intact；H5：`MOCK_NEG_REFLECT` 下 `resume_extract=1`、`match_scores>=1`，bundle 复用不重抽 | 通过 |
| 落库范围 | `graph.py::_final_referenced_spans` + `save_evidence_spans` | 探针 F：保存 doc + HR 通过后 `evidence_spans=12`，等于 state 白名单（含 profile 2 个），alt 未入库，二次保存返回 0 | 通过 |
| 测试诚实性 | `tests/test_repair_candidate_whitelist.py` | 18 个收集用例（15 函数 + 参数化）；无 skip/xfail；无断言删弱；新增覆盖三层、引擎级、共享校验顺序、双 miss、可选维、handler、manifest；门禁 18 项全过 | 通过 |

### 2.1 关键场景独立探针结果

自建探针：`data/_eval_s3c3_tmp/probe_c3.py`（54/54 通过）与 `probe_c3_extra.py`（16/16 通过），不读取 `.env`、不联网、隔离临时 SQLite + 显式构造 `Settings(llm_mode=mock, ...)`。

| 场景 | 观察 | 判定 |
| --- | --- | --- |
| A 原始 P1-1 精确复现（d01 forged → repair 返回同句异 ID alt） | d01 降级 `insufficient_evidence`/`[]`；d04 `scored/5.0`，保持原 `evidence_id` 与原 quote；total 59.6；`repair_calls=1`；alt 不在任何维度/state；候选列表已剔 alt；whitelist 清空；LLM 输入仅 5 键且无 claimed_*；step_runs 无 claimed_* | 通过（P1-1 关闭） |
| B 绕过 handler 注入 `[legal, alt]` | graph 仅保留 legal；d04 与 total 不变 | 通过 |
| C 两个 miss 争抢同句 | d01（先输出）拿到合法 responsibilities ID；d04 同句候选被剔后降级；quote 只归 d01，ach span 未进入最终 evidence_ids | 通过（不双占） |
| D 直接共享校验（白名单 d01、d04 非白名单） | d04 先校验并占句；d01 拒绝且 `evidence_ids=[]`；miss 候选干净、无 `_dim_index` 残留；`invalid_evidence_ids` 含 `same_sentence_duplicate`；不传/`{}` 白名单保持旧行为（d01 用 resp、d04 成 miss） | 通过 |
| H2 逆序输入 `[d04, d01]` + 白名单 d01 | 输出顺序保持 `[d04, d01]`；d04 占句、d01 被拒；结果与顺序恢复正确 | 通过 |
| E handler 直测 | claimed id/quote 过滤生效；篡改 score 9.9/status/conf/gap 被还原为 6.5/`scored`/0.77/原 gap；仅 legal 保留；LLM 输入无 claimed；非 `list[str]` 抛 `INVALID_INPUT`；不传 claimed 字段保持旧行为 | 通过 |
| H3 引擎级篡改字段还原 | repair 后 d01 恢复基线 score/confidence/gap/status；d04 原 id/分值 intact；step_runs 非空且无 claimed_* | 通过 |
| H4 repair 返回候选外 | repair 仅 1 次；d01 降级；d04 原分/原 id intact；未出现 alt | 通过 |
| H5 蓝军 `MOCK_NEG_REFLECT` | `resume_extract` 调用 1 次；`match_scores` 调用 ≥1；bundle 保留 | 通过 |
| F HR 通过落库 | evidence_spans 12 行 = state 白名单（含 profile 2 个）；无 alt；resave=0 | 通过 |

可选维同句场景由候选测试 `test_optional_dim_repair_theft_downgrades_only_optional_dim`、`test_optional_repair_same_sentence_alt_does_not_downgrade_other_optional_dim` 覆盖并通过（本轮定向 81 项包含）；未另起独立可选维探针。

## 3. P2 / 非阻塞观察

- **P2-1（既有环境问题，不阻塞，未扩大）**：默认 `git archive` 全量的既有基线为 `PERSONA_TAMPERED` 47 failed / 619 passed（候选-2 复评与 Lead-2 既有证据；源于仓库 `.gitattributes` 未覆盖 personas/prompts 的 `core.autocrlf=true` 编码问题；候选-3 未触碰该域）。**本轮候选-3 归档全量复跑未完成**（后台任务句柄丢失，日志停在 ~10%，不采信为独立证据）；本轮独立完成的是候选-3 干净归档定向 4 文件 **81 passed**。后续单独硬化，不阻塞 S3。
- **P2-2（既有口径，未变）**：`evidence_audit` 仅落 `state["evidence_audit"]` 与 `step_runs` 白名单摘要（14 键），未新增 `MatchReport`/`report_json`/API 审计卡；候选-3 未改变该口径。若验收要求报告/API 可见审计卡，需另立增量需求。
- **P2-3（同句去重的归一化边界，预存契约，非候选-3 引入）**：`normalize_quote_key` 只做空白折叠，不做大小写/标点归一。独立探针 H1 实测：同一句 quote 带末尾 `。` 与去掉 `。` 分别作为 catalog 中 d04 achievements（`:190:224`）与 d01 responsibilities（`:190:223`）条目时，直接共享校验两维均 `scored`，`invalid_evidence_ids={}`、`misses=[]`（两维 span 重叠 190–223）。三层修复仍关闭「精确同句异 ID」的 P1-1 回归；但若产品口径要求标点/大小写级的语义同句去重，需要扩展归一化契约与回归，建议作为 S5/后续硬化项确认（本轮不阻塞签收）。

## 4. 独立门禁与静态核对

| 检查 | 命令/证据 | 观察结果 | 判定 |
| --- | --- | --- | --- |
| 编译 | `python -m compileall -q app tests` | rc=0 | 通过 |
| 定向测试 | `tests/test_repair_candidate_whitelist.py tests/test_match_score_v2.py tests/test_evidence_v2_s2.py tests/test_scene1_contract.py` | **81 passed in 19.49s**（候选文件 18 项；scene1_contract 8 项） | 通过 |
| 全量 | `pytest -o addopts="" -q` | **673 passed, 1 warning in 206.66s**（warning 为既有 fitz FutureWarning） | 通过 |
| 契约标记 | `pytest -q -m m0_contract/m1_contract/m2_contract/m3_contract` | m0 322 passed（rc0）；m1 **88 passed, 585 deselected, 1 warning in 18.80s**；m2 63 passed（rc0）；m3 11 passed（rc0） | 通过 |
| golden strict | `python scripts/validate_golden.py --strict` | `GOLDEN VALIDATION PASSED (strict=True): 3 JD / 36 resumes / categories 11/11 / injections=2 / pii_hits=0 / errors=0` | 通过 |
| 文档一致性 | `python scripts/check_docs_consistency.py` | `PASS: 6 份文档口径一致（禁止残留 0；冻结口径齐全；README 本地链接全部存在）` | 通过 |
| 干净归档定向 | `git archive 080db4a \| tar` + 4 文件 pytest | **81 passed**（`data/_eval_s3c3_tmp/logs/archive_targeted.log`；archive 文件 LF/资产 7557B、`559f4896…`） | 通过 |
| 干净归档全量 | `git archive 080db4a` + 全量 pytest | 未完成（后台任务句柄丢失，日志停在 ~10%；见 §4.1） | 未完成，不采信为独立通过证据 |
| 变更范围 | `git diff --name-only b7d6a80 080db4a` | 恰 5 文件；无 prompts/README/docs/settings/API/前端/.env/新表/新节点/新边；无 S4/S5/legacy | 通过 |
| prompt 一致性 | 工作树 vs 干净 archive（`read_text` 归一化）逐文件 sha256 | 5 模板全同：match-score `1a1b1a26…`、evidence-audit `9ea3b446…`、resume-extract `fde65947…`、match-evidence-repair `50304c09…`、blue-team-review `c5be6cd9…`；prompt 文本/版本未改 | 通过 |
| 断言审计 | `git diff b7d6a80 080db4a -- tests` | 仅 `tests/test_repair_candidate_whitelist.py`；删除行为重构/改断言，无 skip/xfail、无净删弱；收集 18 项 | 通过 |
| tag/基线 | `git rev-parse <tag>^{commit}` | candidate-3→`080db4a`；candidate-1→`e49d34c`、candidate-2→`904915b`；HEAD=`080db4a`；S1/S2 tag 未动 | 通过 |
| 图契约 | `tests/test_scene1_contract.py`（8 passed） | 16 节点/冻结边契约测试通过；候选未改 graph 拓扑 | 通过 |

### 4.1 干净归档全量

**未完成**：后台 `git archive 080db4a` 全量测试任务句柄在本会话丢失（`job_output` 返回 unknown job），日志 `data/_eval_s3c3_tmp/logs/archive_full.log` 仅到约 10%，未得到最终汇总；不采信为独立证据。既有基线（候选-2 / Lead-2 证据）为默认归档全量 47 failed / 619 passed，47 项均为既有 `PERSONA_TAMPERED` 及下游；本轮未复跑完成，不宣称已独立确认未扩大。默认归档全量不作为本候选通过门；本候选独立验证的干净归档定向 4 文件 81 passed，与 Lead-2 独立归档定向 81 passed 一致。

## 5. 逐项验收核对（Lead-2 7 项重点）

| # | 验收点 | 本轮证据 | 结论 |
| --- | --- | --- | --- |
| 1 | P1-1 原始 Steal 同句异 ID 已关闭（引擎级 + 直接共享校验）；d04 原分/原 id/quote 不被抢 | 探针 A（原始场景）、D（共享校验白名单）、B（绕过 handler）、H3（篡改还原） | 通过 |
| 2 | 三层都独立剔 `claimed_ids`+`claimed_quotes`；绕过面、双 miss、可选维、归一化、空/伪造、catalog 非候选、混合、claimed 不进 LLM/日志/step_runs | 探针 A/B/C/D/E/H2/H4 + 代码核对；可选维由项目测试覆盖；P2-3 记录标点边界 | 通过（P2-3 边界） |
| 3 | 共享校验顺序修正无副作用、输出/miss 顺序恢复、旧行为不变 | 探针 D、H2；`evidence_validation.py:244-262, 431-448` | 通过 |
| 4 | 原分/status/conf/gap 保留、repair≤1、蓝军复用、evidence_spans 仅最终有效引用 | 探针 E/H3/H4/H5/F | 通过 |
| 5 | 测试诚实性（18 项覆盖三层、无删弱/skip/xfail、断言真的拒绝同句异 ID） | 静态 diff + 18 项收集 + 定向 81/全量 673 通过 | 通过 |
| 6 | 范围合规与无回归（全量、四契约、scene1、golden、check_docs、干净 archive；50 kit/API 由既有回归覆盖） | 5 文件范围、门禁表、归档 81；完整 50 kit/resume-009 本轮由 targeted 的 S2 31 项回归覆盖，未另起独立 HTTP/50-kit 探针 | 通过（沿用既有独立证据） |
| 7 | P2 口径未越界（P2-1 留 S5、P2-2 文档 S5、P2-3 签收升级说明、P2-4 留 S5） | 既有 P2-1/P2-2 未改变；新增 P2-3 为预存归一化边界，未扩范围 | 通过 |

## 6. 未验收边界

- 真实 LLM Provider（非 Mock）下的 match-score/repair/evidence-audit 行为、真实网络/重试/超时与阈值调优未在本轮验收；本轮为确定性 MockProvider + 直接共享校验/引擎探针。
- 50 份 synthetic kit 与 resume-009 FastAPI 端到端本轮未另起独立 HTTP 探针；由 `tests/test_evidence_v2_s2.py` 31 项（targeted 81 的一部分）与全量回归覆盖，历史独立证据见 S2 review-002 / S3 review-001。
- 标点/大小写级语义同句去重未实现（P2-3）；空 quote/纯空白 quote 的跨维行为未单独对抗验证。
- S4 人工标注 golden 维度级复核、S5 真实 A/B 对照、多进程/多 worker 并发、旧 8000 服务重启验收均未执行（8000 未动）。
- 默认干净归档全量 47 项既有 `PERSONA_TAMPERED` 基线来自候选-2 / Lead-2 既有证据；本轮候选-3 归档全量复跑未完成（不采信为独立确认），仅独立确认了候选-3 干净归档定向 81 passed。

## 7. 结论与签收建议

- **结论：通过**（P0=0 / P1=0 / P2=3，均非阻塞）。候选-3 关闭了 review-002 的 P1-1 同句异 ID 抢占回归，三层防御、顺序还原、旧行为兼容、字段还原、repair 上限、蓝军复用、落库白名单与审计隔离均有独立证据；范围严格限于 5 文件，无越界改动，全量/定向/四契约/golden/check_docs/干净归档定向全绿。
- 建议 lead-2 签收 `evidence-v2-s3-candidate-3` 并允许进入 S4；签收记录建议注明 P2-3（同句去重仅空白归一化，标点/大小写变体未覆盖）作为后续硬化/契约确认项，P2-1/P2-2 沿用既有归档与环境口径。
- 本报告仅新增 `docs/reviews/evidence-v2-s3-review-003.md`；未修改产品代码/测试/配置/既有文档；未 commit/push；未动 tag/8000；临时物 `data/_eval_s3c3_tmp` 已在交付前清理；未联网、未读改 `.env`。
