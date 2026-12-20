# 证据 v2 · S3 修复候选-2 独立复评报告（review-002）

## 0. 复评对象与边界

| 项目 | 值 |
| --- | --- |
| 候选 tag | `evidence-v2-s3-candidate-2`（附注 tag 对象 `e7e776a18db165b016d124ec1a00ce6266f8272e`） |
| 候选 commit | `904915b69d720a8e7540b9c77178101e4572cf0d`（下称 `904915b`） |
| 父提交 | `c38de38`（review-001 归档） |
| 复评基线 | `5914fcc`（S2 签收）；上一轮候选-1 `e49d34c` 未动 |
| 候选变更 | 6 files, +755 / -5：`app/engine/graph.py`、`app/engine/state.py`、`app/services/evidence_validation.py`、`app/skills/scenario1.py`、`tests/test_repair_candidate_whitelist.py`（新增 664 行）、`tests/test_skills.py`（5 行） |
| 工作树 | clean；`git diff --check c38de38 904915b` rc=0；未 push，未改任何既有归档/文档 |
| 冻结基线 | M3 基线 `8e1d3be` 仍存在；`evidence-v2-s1-accepted` / `evidence-v2-s2-accepted` tag 未动 |

本轮为**修复候选-2 窄复评**：核 P1-1「repair 候选白名单」三层防御及语义、断言/范围、S3 其余门禁交叉复核；不重复扩张到 S3 全量功能验收，S3 其余功能的上一轮独立证据见 `docs/reviews/evidence-v2-s3-review-001.md`。

## 1. 结论

**变更请求（P0=0，P1=1，P2=2）**

- **P1-1 未关闭（残留）**：repair 最终过滤只剔除已占用的 **evidence_id**，没有剔除已占用的**归一化引文**（同句异 ID）。当同一条真实句子在 catalog 中同时存在「其他维度可用的字段 ID」与「miss 维度合法字段 ID」时，修复 LLM 可选取前者；共享校验按维度顺序先占该句，导致原本有效的**核心维度被降级**、`total=None`。该路径不伪造引文，但违反「修复不得影响其他维度」「候选未被占用」的验收口径，且会使 `A` 场景之外的正常维度被误伤。
- 候选-2 已修复的三条路径均通过独立验证：直接传 victim/forged ID、绕过 handler 在 graph 装配层注入、repair 中顺手改分/状态/置信度/gap，均被拦截或还原。
- 其余门禁、范围、断言、归档兼容性均符合；未发现 S3 新增的越界改动。

## 2. 候选-2 修复项核对

| 修复项 | 实现位置 | 独立核对结果 | 结论 |
| --- | --- | --- | --- |
| P1-1 第一层：handler 候选过滤 | `app/skills/scenario1.py:859-872` | `candidates_by_miss` 取 miss 的 `candidate_evidence_ids`；候选外/伪造 ID 被丢弃；回填原 score/status/confidence/gap | 通过（单层） |
| P1-1 第二层：graph 装配前过滤 | `app/engine/graph.py:1053-1092` | 对每个 miss 用白名单过滤，无合法候选时保留原 miss 不装配空 scored；不修改非 miss 维度 | 通过（单层） |
| P1-1 第三层：共享校验逐维白名单 | `app/services/evidence_validation.py:214-217, 263-264, 415-417` | `allowed_evidence_ids_by_dim` 生效；`evidence_verify` 读取 `repair_candidate_whitelist` 传入（`graph.py:967-981`） | 部分通过（见 §3） |
| 白名单生命周期 | `graph.py:969-981, 996/1008/1016/1046/1093` | 仅 repair 后传递，后续节点清空；未泄露到普通 match_draft/蓝军路径 | 通过 |
| 顺手改分/状态/置信度/gap | `scenario1.py:870-872` | 以 `by_miss` 原始值覆盖；repair handler 输出 `status="scored"` 固定；非法状态由 `_normalize_dimensions_v2` 拒绝 | 通过 |
| 直接绕过 graph 装配 | graph 第二层过滤 + 共享校验 | 自建探针 E：monkeypatch registry 返回 `ev:forged:...` / victim ID，被过滤；d02 保持 `scored`/7.0 | 通过 |
| P1-1 回归测试 | `tests/test_repair_candidate_whitelist.py` | 新增 8 个测试函数（11 个 pytest 用例），覆盖 victim/ forged / 绕过 / 改分 / 原字段保留 / 审计 / 蓝军复用；**未覆盖同句异 ID 残留** | 覆盖不足（P1 残留） |

## 3. P1-1 残留：repair 候选集未剔除「同句异 ID」

### 3.1 根因

`validate_dimension_evidence` 在正常维度循环中同时记录两类占用：

- `claimed_ids[eid] = dim_id`（`app/services/evidence_validation.py:394-395`）
- `claimed_quotes[qk] = dim_id`（`app/services/evidence_validation.py:395-398`）

候选生成阶段（`:317-326`）对**同 ID** 与**同句**都做过滤，但只依据**已处理维度**的占用；miss 行的候选在进入循环前生成。最终过滤（`:415-417`）只做：

```python
miss["candidate_evidence_ids"] = [
    eid for eid in miss.get("candidate_evidence_ids", []) if eid not in claimed_ids
]
```

没有 `claimed_quotes` 过滤，也没有按候选的 quote 做同句剔除。因此当后处理维度占据某句后，先处理的 miss 的候选列表仍可能包含「同句但不同 field 的 ID」。

catalog 的 ID 由 `doc_id:slot.field:<span>` 组成，同一句在 `work_experience.responsibilities` 与 `work_experience.achievements` 下会生成两个不同 ID（`_rebuild_slots` / `field_in_item` 机制）；d04 规则允许 `achievements` 量化证据、d01（工作经历）允许 `responsibilities` 等字段，故同一句可同时成为两个维度的合法候选。

### 3.2 引擎级独立复现（`data/_eval_s3c_tmp/probe_s3c.py` 场景 D）

构造：真实 `ScreeningEngine` + `PII_RESUME`，MockProvider 在 `match_draft` 初评把 d01 证据伪造成 `ev:forged:d01`，使其进入 repair；d04 为合法 scored/5.0 且其 quote 与 d01 候选中的另一个 ID 同句。repair 返回：

```python
d01.evidence_ids = ["ev:doc-probe:work_experience.responsibilities:190:224"]
```

repair 请求的候选集中同时包含合法 d04 同句候选 `...achievements:190:224`（`repair_candidates_contain_alt=True`），也包含最终被选中的 `...responsibilities:190:224`（`candidate_whitelist_contains_alt=True`）。

修复后独立观测：

| 维度 | 修复前 | 修复后 |
| --- | --- | --- |
| d01 | 伪造引用，应被降级 | `scored` / 7.0，quote = d04 原引文（`...responsibilities:190:224`） |
| d04 | 有效 `scored` / 5.0 | `insufficient_evidence` / score None / evidence_ids `[]` |
| 总分 | 正常数值 | `None`（`evidence_flags` 含 `insufficient_core:d04`、`evidence_downgraded:d04`） |
| 最终白名单 | — | `{}`（repair 后清空；问题发生在 repair 后的共享校验） |

### 3.3 直接共享校验独立复现

直接调用 `validate_dimension_evidence`：d01 初始为 miss，候选集合含 15 个 ID，其中有 `ev:doc-probe:work_experience.responsibilities:190:224`，但不含 d04 原 `...achievements:190:224`；传入 `allowed_evidence_ids_by_dim={"d01": {alt_id}}`。结果：

- d01 被校验为 `scored`（占用了 d04 的同句引文）；
- d02 保持 `scored` 并保留原 ID；
- d04 降级为 `insufficient_evidence`，miss 原因 `same_sentence_duplicate`。

### 3.4 影响与建议修复

- **影响**：修复动作可被对抗性/不稳定的 repair 输出利用，令本应通过的核心维度（d04 等）被降级，进而导致总分 `None`、HR 决策保守化/重新人工；虽未伪造引文，但破坏「repair 只重选证据、不得影响其他维度」的 P1 验收条件。
- **建议**：在 `validate_dimension_evidence` 最终过滤（`:415-417`）及候选生成阶段，基于候选的归一化 quote 过滤 `claimed_quotes`（同句异 ID 一律从 miss 候选中剔除）；或对 miss 候选做一次与完整维度相同的「同句去重 + 字段规则」再收窄，确保白名单中不存在任何与已通过维度同句的 ID。补一条同句异 ID 的引擎/单元回归（含 d04 被保住、total 保持数值的断言）。
- **判定**：在本修复前，P1-1 不能签收关闭；候选-2 的「三层防御」在本路径上均未生效（三层均信任已生成的候选集）。

## 4. 非阻塞观察（P2=2，OBS=1）

- **P2-1（既有环境问题，不阻塞）**：干净 `git archive 904915b` 默认全量 `47 failed, 619 passed, 1 warning in 195.60s`，47 项全部是 `PERSONA_TAMPERED` 及下游（`personas/friendly_hr/persona.md` 等因 `core.autocrlf=true` 变 CRLF），与 Lead-2 给出的基线数量一致，**不是 S3 新增**；`git -c core.autocrlf=false archive` / 工作树定向 66 passed。属仓库级 `.gitattributes` 未覆盖 personas/prompts 的既有问题，后续单独硬化；不阻塞 S3 候选-2。
- **P2-2（设计边界，待产品确认）**：`evidence_audit` 结果落 `state["evidence_audit"]`（`app/engine/state.py:56`）与 `step_runs` 白名单摘要（`app/engine/step_recorder.py:361-381`，14 键）；`MatchReport`/`report_json`/API 响应未暴露审计卡（`app/domain/models.py`、`app/services/matching.py`、`app/api` 无 `evidence_audit` 字段）。与 plan §5.4 列举的元数据一致，但若验收要求「报告/API 可见审计卡」需另立增量需求；本轮不改。
- **OBS-1（测试观察，不计 P2）**：`tests/test_skills.py::test_r08_negative_tampered_match_quote_and_repair_only_requested` 将断言从 `d["evidence_ids"] == [fake]` 改为 `== []`，并保留 `rechecked misses == {"d04","d05"}`；这是候选-2 白名单语义的显式契约更新（更强，不是放宽），且注释说明；建议后续在回归用例中把「fake 必须为空、原分保留」并入新文件，避免只靠 r08。

## 5. 门禁独立复现（evaluator-2）

| 门禁 | 命令/方式 | 观测结果 | 结论 |
| --- | --- | --- | --- |
| compileall | `.venv/Scripts/python.exe -m compileall -q app scripts` | rc=0 | 通过 |
| full | `pytest -o addopts= -q` | **666 passed, 1 warning in 192.89s**（warning 为既有 fitz FutureWarning） | 通过 |
| targeted | `pytest -o addopts= -q tests/test_repair_candidate_whitelist.py tests/test_match_score_v2.py tests/test_evidence_v2_s2.py` | **66 passed in 18.43s** | 通过 |
| m0 | `pytest -q -m m0_contract` | 322 passed, 344 deselected in 53.19s | 通过 |
| m1 | `pytest -q -m m1_contract` | 88 passed, 578 deselected in 19.41s | 通过 |
| m2 | `pytest -q -m m2_contract` | 63 passed, 603 deselected in 56.11s | 通过 |
| m3 | `pytest -q -m m3_contract` | 11 passed, 655 deselected in 7.81s | 通过 |
| scene1 contract | `pytest -q tests/test_scene1_contract.py` | 8 passed in 2.05s | 通过 |
| golden strict | `python scripts/validate_golden.py --strict` | `PASSED (strict=True): 3 JD / 36 resumes / categories 11/11 / injections=2 / pii_hits=0 / errors=0` | 通过 |
| check_docs | `python scripts/check_docs_consistency.py` | `PASS: 6 份文档口径一致（禁止残留 0；冻结口径齐全；README 本地链接全部存在）` | 通过 |
| diff check | `git diff --check c38de38 904915b` | rc=0，无输出 | 通过 |
| 干净归档定向 | 默认 `git archive 904915b` 解包后定向 66 用例 | 66 passed in 17.08s（asset/prompt hash 在归档 LF/CRLF 归一化下一致） | 通过 |
| 干净归档全量 | 默认 `git archive 904915b` 全量 | 47 failed, 619 passed, 1 warning in 195.60s（47 均为既有 PERSONA_TAMPERED） | 非阻塞发现（P2-1） |

## 6. 综合独立对抗探针（29 项断言：29 passed / 0 failed；其中 2 项为 P1-1 残余复现断言）

脚本 `data/_eval_s3c_tmp/probe_s3c.py`，隔离 Settings/临时 SQLite，不读 `.env`，不联网；独立构造 MockProvider（注入初始伪造 d01 / 篡改 repair 输出）。`checks_failed=0` 指探针自身断言全通过；其中「纯共享校验同句异 ID」「D 引擎级同句异 ID」两项断言确认了 P1-1 残留（不是产品通过）：

| 场景 | 目的 | 观测 | 结论 |
| --- | --- | --- | --- |
| 基线 | 正常流程 total 稳定 | total=59.6，10 维 scored，audit verified/supported | 通过 |
| 纯共享校验 | 同句异 ID | d01 占 d04 引文，d04 `same_sentence_duplicate` | 未通过（P1-1 残留） |
| A | victim 盗用（d01 用 d02 原 ID） | d01 降级、d02 保持 7.0/原 ID、total None、无伪造引用入库 | 通过 |
| B | mixed 输出（victim + forged + 合法候选 + 改分/改状态/改置信度/gap） | 仅装配合法候选；d01 保留 score 8.0 / confidence 0.87 / gap `orig-gap`；total 61.4；d02 未被碰 | 通过 |
| C | optional 非核心降级 | d08 `optional_missing`/0.0，d02 不变，total=59.6 | 通过 |
| D | 引擎级同句异 ID | d04 被误降级，total None | 未通过（P1-1 残留） |
| E | 绕过 graph 装配（handler 层直返 victim/forged） | 第二层过滤生效，d02 scored | 通过 |
| F | evidence-audit 三路（低置信 0.3 / unsupported / 非法 JSON） | 分别 manual / reject / unverified(`LLM_BAD_JSON`)；total 始终 59.6，不置 ERROR | 通过 |
| G | 蓝军 `MOCK_NEG_REFLECT` | resume_extract=1、match_scores=2、evidence_audit=1；bundle 保留，whitelist 清空 | 通过 |
| H | HR 通过后落库 | evidence_spans=12、等于 state evidence_ids、无 forged/victim；d01 span 正确 | 通过 |

静态核对：HEAD=`904915b`，tag 指向一致；`git diff --name-only c38de38 904915b` 仅 6 文件；9 个 manifest；16 节点常量未变；5 个相关 prompt 在工作树与默认归档（`read_text` LF 归一化）哈希一致（match-score `1a1b1a26…`、evidence-audit `9ea3b446…`、resume-extract `fde65947…`、repair `50304c09…`、blue-team `c5be6cd9…`）。

## 7. 逐项验收核对（Lead-2 10 项）

| # | 验收点 | 本轮证据 | 结论 |
| --- | --- | --- | --- |
| 1 | match-score@v0.2 只输出 id/status/score/confidence/gap/evidence_ids，quote/span 后端回填；篡改 quote/score/confidence/status 不改分或吞 evidence_ids | 上一轮 review-001 独立探针 + 本轮 full/targeted/归档 66；candidate-2 未改该路径；本轮实测 repair 改分/状态/置信度/gap 被还原（场景 B/C） | 通过（沿用+复核） |
| 2 | 伪造/跨节/越槽位/未核验/跨维重复/同句重复拒绝；d10 仅 major；d04 需量化；d07/d11 去重 | 纯共享校验、A/B/D 场景；`same_sentence_duplicate` 与 `quantitative_evidence_required` 等；D 暴露同句异 ID 残留 | 未通过（P1-1 残留；其余通过） |
| 3 | repair 最多 1 次、仅从已核验候选重选、原分/状态/gap/confidence 保留 | 场景 B/C + handler/graph 源码；`_repair_limit`/`repair_attempts`；但候选集未排除同句异 ID | 未通过（P1-1 残留） |
| 4 | 共享校验出现在 match_draft 初评、repair 复验、evidence_verify、蓝军复评四处 | 源码 `_shared_validate_dimensions` 调用点 + 蓝军 `MOCK_NEG_REFLECT` 场景 G；`graph.py:785-810` 入口 + `:967-981` + `:1155` | 通过 |
| 5 | evidence-audit 独立调用、不复用抽取自评；固定 5 键；阈值 0.6/0.75/0.9 只分流不改 total；失败三路显式 unverified 不通过不置 ERROR；step_runs 14 键白名单；audit 元数据与报告/API 一致 | 场景 F 三路；`scenario1._evidence_audit` 5 键、`step_recorder` 14 键白名单；`step_runs` 与报告/API 一致性见 P2-2（仅 state/step_runs，无 API 字段） | 通过（阈值调优未验收；P2-2 记录） |
| 6 | 模型加法字段/API 兼容（DimensionScore.evidence_ids、MatchReport 新字段、evidence_map/catalog_dimension_map、taxonomy 0.2.0）；catalog 映射 11 维一致；evidence_spans 仅最终引用 span 幂等落库 | S3 review-001 独立证据；本轮 full/targeted；场景 H evidence_spans=12 等于 state evidence_ids、无未被引用 span、无重复 | 通过（沿用+复核） |
| 7 | 16 节点/23 冻结边未变；resume-extract 在 match_draft 开头且不改冻结契约；蓝军复用 bundle 不重抽 | 源码常量/静态核对；场景 G 调用计数 `resume_extract=1/match_scores=2/evidence_audit=1`；bundle 保留 | 通过 |
| 8 | prompt_hash 与 clean archive 双快照一致；real 无静默回退；Mock 输入感知 | 工作树/归档 13 模板 hash 全同；clean archive targeted 66 passed；S2 已验收 real 无静默回退路径未被本轮修改 | 通过（沿用+复核） |
| 9 | 默认归档全量 47 PERSONA_TAMPERED 未扩大；既有断言无删弱；S3 diff 严格限 27 文件（无 S4/S5/legacy/settings/docs/reviews/README/前端/.env/新表/新图节点） | 归档 47 failed/619 passed 与基线一致；diff 6 文件（在 27 文件上限内），仅测试断言按新契约更新；无越界文件 | 通过（P2-1 既有环境观察） |
| 10 | 未验收边界如实列明 | 见 §8 | 通过（披露完整） |

## 8. 未验收边界

- 真实 LLM Provider（OpenAI 等）下的 match-score/repair/audit 行为、真实网络/重试/超时与 `threshold` 调优（本轮全为 MockProvider + 确定性校验；阈值 0.6/0.75/0.9 仍标注未调优/未验收）。
- S3 人工标注 golden 的维度级复核（S4）、真实 A/B 对照（S5）、多进程/多 worker 并发、旧 8000 服务重启验收（本轮均未执行；`8000` 未动）。
- 干净归档默认全量 47 项既有 `PERSONA_TAMPERED`（环境/编码问题，非 S3 改动；已由 P2-1 披露，默认归档下不能宣称全绿，但定向 66 通过且与 Lead 基线一致）。
- 同句异 ID 跨维冲突在真实模型/真实 catalog 全量数据上的出现频率与影响面（本轮已用确定性引擎复现 P1-1；修复后需回归）。

## 9. 结论与建议

- **结论：变更请求**（P0=0 / P1=1 / P2=2）。候选-2 已关闭 victim 直接盗用、篡改分数、绕过装配等路径，但未关闭「repair 候选集未剔除已占用同句异 ID」的残留，P1-1 不能签收。
- 建议 coder-2 在候选生成/最终过滤阶段增加**按归一化 quote 剔除 `claimed_quotes`**（同句异 ID 一并剔除），并在 `tests/test_repair_candidate_whitelist.py` 补引擎级/单元级同句异 ID 回归（断言 d04 保持 `scored` 与原始分数、total 为数值、引文不跨维）；修复后重新出候选-3，由 lead-2 独立门禁并派独立复评。
- 本报告仅新增 `docs/reviews/evidence-v2-s3-review-002.md`；未修改任何产品代码/测试/配置/既有文档；未 commit/push；未动 tag 与 8000 服务；临时物 `data/_eval_s3c_tmp` 已清理，Redis/DB 无残留（隔离临时 SQLite 已在临时目录清理）。
