# 证据 v2 / S3（`match-score@v0.2` + `repair-evidence@v0.2` + `evidence-audit`）签收记录（001）

- 日期：2026-12-20
- 签收人：lead-2（执行 Lead）；独立复评：evaluator-2（`docs/reviews/evidence-v2-s3-review-001.md` / `-002.md` / `-003.md`）
- 候选链：`evidence-v2-s3-candidate-1` → `e49d34c`（复评 001 变更请求，P1-1 跨维盗用）；`evidence-v2-s3-candidate-2` → `904915b`（复评 002 变更请求，P1-1 残余同句异 ID）；`evidence-v2-s3-candidate-3` → `080db4a`（复评 003 **通过**，P0=0/P1=0/P2=3 非阻塞）
- 结论：**通过并签收 S3**（复评 003：P0=0 / P1=0 / P2=3 非阻塞）；允许在 S3 基线上按 lead 正式派单启动 S4。S4/S5 尚未实施；M3 用户验收代码基线 `8e1d3be` 不动；未 push；旧 tag（`evidence-v2-s3-candidate-1/2/3`、S1/S2 签收与候选 tag、M3/RAG 基线 tag）均未移动。

## 1. 交付范围与关键实现

S3 在既有 16 节点 / 23 边冻结图与 16 节点契约不变的前提下，落地证据 v2 的评分、修复与独立审计：

- **`match-score@v0.2`**：Prompt 升至 v0.2；LLM 输入只见 `job/rubric_dims/dimension_rules/evidence_catalog`（脱敏目录），不传整篇原文与 job 全文；LLM 输出仅 `id/status/score/confidence/gap/evidence_ids`，不再输出/信任 quote/span；后端按证据目录回填 `evidence_ids`，主引用确定性回填单 `quote/span`；LLM 篡改 quote/score/confidence/status 不改分、不吞 `evidence_ids`。
- **`repair-evidence@v0.2`**：≤1 次；仅接收每个 miss 的原因与 `candidate_evidence_ids`，从已核验候选目录重选；恢复原 `score/status/confidence/gap`（原分不变）；新增三层候选白名单：handler 按 miss 候选过滤（保序去重、丢弃候选外），graph 装配前再筛（空则保留原 miss 维度不替换）并传 `claimed_evidence_ids/claimed_quotes`，共享校验 `validate_dimension_evidence(..., allowed_evidence_ids_by_dim=...)` 作为第二层拦截；最终 miss 候选同时剔除他维已占 `claimed_ids` 与归一化 `claimed_quotes`（同句异 ID 不可抢占）；传白名单时先校验非白名单维度再校验 repair 维度并还原输出/miss 顺序；不把 `claimed_*` 暴露给 LLM/输入渲染。
- **独立 `evidence-audit` Skill**（order=9，prompt v0.1）：独立调用、不复用 `resume-extract` 自评；固定 5 键输出（status/supported/confidence/rubric_version/checks；handler 注入确定性 5 键版本/阈值/启发式元数据）；阈值 `0.6/0.75/0.9` 仅用于 pass/manual/reject 分流，**不进入 total/维度分**；失败/超时/非法 JSON 三路径显式 `unverified`，不置 ERROR、不改变分数；`step_runs` 白名单 14 键（无 quote/原文/PII/reason）；audit 元数据只进 `state` + `step_runs`（未进 MatchReport/report_json/API，见 P2）。
- **共享校验四处生效**：`match_draft` 初评、`repair-evidence` 复验、`evidence_verify`、`blue_team_reflect` 复评统一走 `evidence_validation.py`（2 处显式 + 2 处经 `evidence_verify` 路由）；维度→槽位/字段允许、d04 量化、d10 仅 `education.major`、`summary`/`self_evaluation` 不作独立证据、跨维去重、同句去重、主引用回填与降级规则一致。
- **蓝军复评复用 bundle**：`resume-extract` 只调用 1 次，蓝军复评只重评不重抽（Mock 计数 `resume_extract=1`、`match_scores=2`、`evidence_audit=1`、`blue_team_review=1`）。
- **图与模型加法字段**：`match_draft` 开头 `resume-extract`→`match-score@v0.2`→独立 `evidence-audit`；`evidence_verify` 共享校验；`repair_evidence` ≤1 后复验；`blue_team_reflect` 复用；16 节点/8 条冻结边（含新增边条件）契约测试通过；`DimensionScore.evidence_ids`、`MatchReport` 加法元数据（`dimension_evidence_ids`、`dimension_catalog_evidence_ids` 等）、`evidence_map` 覆盖（未匹配 catalog 的 fallback 置空 slot/field 不猜维度）；无新 DB 表、无 API 形状破坏。
- **taxonomy 0.2.0**：`config/rubrics/resume_taxonomy.yaml` 新增 11 维 `evidence_dimensions`（d01–d11 允许槽位/字段与 d04 量化、d10 major_only/no_degree_or_school 约束）；`config 4→5` 与 L2 旧缓存缺项自愈延续 S1/S2；旧缓存含 0.1.0 taxonomy 时按 fail-closed 要求显式 `config-sync`（见 §3 升级说明）。
- **既有断言显式更新**：`EXPECTED_NAMES` 8→9、`TEMPLATE_NAMES` 12→13、Skill order/主 `prompt_version`（match-score/repair v0.2、evidence-audit v0.1）与白名单测试同步显式更新；未删弱断言、无 skip/xfail；S3 定向新增 `tests/test_match_score_v2.py` 24 项，`tests/test_repair_candidate_whitelist.py` 18 项、`tests/test_evidence_v2_s2.py` 31 项、`test_scene1_contract.py` 8 项；无 S4/S5、legacy、settings、前端、docs/README/settings/.env 改动。

## 2. 缺陷历史与封堵证据（候选-1 → 候选-2 → 候选-3）

- **候选-1 `e49d34c`（review-001 变更请求，P1-1）**：`repair-evidence` 未强制 miss 的 `candidate_evidence_ids` 白名单，repair 可跨维盗用其他维合法 `evidence_id`，独立探针 `probe_steal` 令 d02 被误判 `cross_dimension_duplicate` 降级、`score_status=insufficient_evidence`、`total=None`（基线 59.6/scored）。→ 候选-2 加 handler/graph/共享校验三层候选白名单。
- **候选-2 `904915b`（review-002 变更请求，P1-1 残余）**：三层只剔 `claimed_ids`，未剔 `claimed_quotes`；repair 可返回同句异 ID 的合法 `evidence_id`（如 `work_experience.responsibilities:190:224` 抢 `work_experience.achievements:190:224` 的同一句），导致 d04 被 `same_sentence_duplicate` 反降级；直接共享校验与引擎级场景均独立复现。→ 候选-3 在三层同时剔除 `claimed_ids` + 归一化 `claimed_quotes`，共享校验由 `graph` 计算非 miss 维已占 ID/quote 并排序先验，handler 校验可选 `claimed_*` 类型并过滤，graph 装配按累计 used ids/quotes 先到先得；manifest 仅追加可选输入字段，不改 prompt 版本/hash。
- **候选-3 `080db4a`（review-003 通过）**：独立引擎级场景 D 确认 d04 保持 `scored/5.0/原 evidence_id/原 quote` 不变、无 `evidence_downgraded`/`same_sentence_duplicate` 旗标、`repair=1`、alt 未进 state/DB；d01 自身按原 miss 降级；混合合法+同句只留合法候选、`total=59.6/scored`；直接共享校验传白名单时 d04 先占、alt 记 `same_sentence_duplicate`、d01 miss 候选不含 alt。

## 3. 独立门禁与复评证据矩阵（候选-3 `080db4a`）

Lead-2 独立门禁（干净 `080db4a`，TMP/TEMP/TMPDIR 指向仓库内，日志 `data/_lead_s3_gate/c3/`，已清临时目录）：

| 检查 | 实测结果 | 结论 |
| --- | --- | --- |
| `python -m compileall app scripts` | rc=0 | 通过 |
| 全量 `pytest -o addopts="" -q` | **673 passed, 1 warning**（175.62s，唯一 warning 为既有 fitz FutureWarning） | 通过 |
| 契约计数 | m0 322（53.22s）/ m1 88（17.96s）/ m2 63（51.95s）/ m3 11（7.03s） | 通过 |
| S3 定向 4 文件 | **81 passed**（17.44s；`test_repair_candidate_whitelist.py` 18 项、`test_match_score_v2.py` 24 项、`test_evidence_v2_s2.py` 31 项、`test_scene1_contract.py` 8 项） | 通过 |
| `test_scene1_contract.py` | 8 passed（1.75s） | 通过 |
| `validate_golden.py --strict` | PASS（3 JD / 36 resumes / categories 11/11 / injections=2 / pii_hits=0 / errors=0） | 通过 |
| `check_docs_consistency.py` | PASS（6 份文档口径一致） | 通过 |
| `git diff --check b7d6a80..080db4a` | rc=0 | 通过 |
| 干净 `git archive 080db4a` 定向 4 文件 | **81 passed**（18.60s；默认与 `core.autocrlf=false` 均 81 passed，归档快照目录已删） | 通过 |
| `git status --short`（提交内容） | 空；仅 5 文件 +746/-28，无截图/临时物入库 | 通过 |

Lead-2 独立对抗探针（不依赖项目测试夹具）：`data/_lead_s3_probe/probe_p1_c3.py`（输出 `data/_lead_s3_gate/c3/probe_d.out`，**RC=0**）：
- 基线：`total=59.6/scored`；d04 `scored/5.0`，victim id=`ev:resume:app-w:work_experience.achievements:190:224`，quote=「主导服务拆分，接口 P99 延迟下降 60%，团队 5 人协作交付。」；
- `same_sentence`：d01 初始 forged → repair 返回同句异 ID `ev:resume:app-w:work_experience.responsibilities:190:224` → **d04 保持 scored/5.0/原 id/原 quote 不变，downgraded=['d01']，无 d04 降级/同句旗标**；d01 `insufficient_evidence/None/[]`；`total=None/insufficient_evidence`（因 d01 core 自身 miss 降级，非 d04）；repair_calls=1；whitelist 清空；
- `mixed`：repair 返回 [d01 合法候选, alt] → 仅保留合法候选 `ev:resume:app-w:work_experience.responsibilities:138:189`，d01 `scored/7.0`，d04 不变，`total=59.6/scored`；
- `direct` 共享校验（传 `allowed_evidence_ids_by_dim={"d01":{alt}}`，d01 alt 先传入、d04 victim 后传入）：白名单顺序修正后 d04 先占同句 → d04 `scored/5.0/原 id`，d01 `scored/7.0/evidence_ids=[]`，alt 记 `same_sentence_duplicate`，d01 miss 候选=[]。

evaluator-2 独立复评（`docs/reviews/evidence-v2-s3-review-003.md`，109 行）：compileall rc0；定向 4 文件 **81 passed**（19.49s）；全量 **673 passed, 1 warning**（206.66s）；m0 322 / m1 88 / m2 63 / m3 11；golden strict / check_docs PASS；`git diff --check` rc0；干净 `git archive 080db4a` 定向 **81 passed**；工作树与归档 5 个 prompt 文本 sha256 全同；自建 `probe_c3.py` 54/54 + `probe_c3_extra.py` 16/16 全过（A 原始 P1-1 同句异 ID 关闭、d04 不变、alt 不入 state/DB、LLM input 仅 5 键无 claimed、step_runs 无 claimed；B graph 绕过注入 [legal,alt] 仅留 legal；C 双 miss 抢同句不双占；D 直接共享校验白名单顺序/旧行为不变；E handler 篡改还原/类型非法 `INVALID_INPUT`；H3 引擎级篡改还原；H4 repair 仅 1 次候选外只降级目标；H5 `MOCK_NEG_REFLECT` `resume_extract=1` 蓝军不重抽；F HR 通过后 `evidence_spans=12=state` 白名单（含 profile 2）、无 alt、重存=0）；P0=0 / P1=0 / 建议签收。

## 4. P2 非阻塞边界、口径与升级说明

- **P2-1（既有 archive 基线）**：默认 `git archive` 在 `core.autocrlf=true` 下对 `config/personas/**`、`prompts/**` 的 CRLF 转换致 `PERSONA_TAMPERED`（候选-2/Lead-2 既有证据 47 failed/619 passed，非 S3 引入）；本轮归档全量后台复跑句柄丢失、日志停在约 10%，报告如实记为**未完成、不采信**，独立完成的是归档定向 81 passed 与 prompt 文本 sha 一致；修复归属后续小提交（`.gitattributes -text` + 门禁），修复前不宣称默认 archive 全量绿。
- **P2-2（audit 可见性口径）**：`evidence_audit` 只在 `state` + `step_runs` 14 键白名单可见，未进入 `MatchReport/report_json/API`；是否对外暴露与字段清单留 S5 拍板口径，本轮不改 API/模型。
- **P2-3（同句归一化边界）**：`normalize_quote_key` 只做空白归一，不做大小写/标点归一；evaluator-2 探针 H1 实测同句带/不带末尾 `。` 的 `achievements:190:224` 与 `d01 `190:223` 可分别通过（`invalid={}`, `misses=[]`）；这是预存契约边界、非候选-3 引入，精确同句异 ID 的 P1-1 已关闭；若需标点/大小写级去重另立增量。
- **“四处共用校验”文档口径**：S5 需写明实际 2 处显式共享校验 + 2 处经 `evidence_verify` 路由（`blue_team_reflect` 等），不重复堆调用。
- **taxonomy 0.2.0 升级说明（P2-3 既有配置缓存边界）**：旧 L2 Redis bundle 若仅含 5 项但 `rubric:resume_taxonomy` 为 0.1.0 或旧版本，加载/校验按 fail-closed 显式报错（不静默用旧 taxonomy）；升级需执行 `python scripts/config_sync.py` 或清理旧 L2 缓存后重新同步（显式操作，不自动漂移）。
- **未验收边界**：真实 LLM（真实 Key/网络）下 `resume-extract`/`match-score@v0.2`/`evidence-audit` 抽取质量、证据命中率/错位率/跨维重复率、时延 p95/token 成本与 audit 阈值校准（0.6/0.75/0.9 仅启发式分流、未标定）；标点/大小写级同句去重；S4 golden 6–8 份人工标注与前后对比、50 套件/resume-009 HTTP 独立探针本轮未另起（由 S2 定向 31 项回归覆盖）；默认 archive 全量绿（见 P2-1）；真实 Redis 集群/多 worker/旧 8000 进程未重启验证；前端未改（本轮无前端验收）；S4/S5 未开始，M3 用户验收仍待用户，M4 未启动。

## 5. 签收决定

- 按候选 `080db4a`（`evidence-v2-s3-candidate-3`）签收 S3，附注签收 tag `evidence-v2-s3-accepted` 指向本记录所在提交。
- 保留 `evidence-v2-s3-candidate-1`（`e49d34c`）、`-candidate-2`（`904915b`）、`-candidate-3`（`080db4a`）与 S0/S1/S2 签收/候选 tag、`rag-bge-accepted`、`m3-fix-accepted`、M3 基线 `8e1d3be` 不动。
- S4 仅在 lead 正式派单后按 plan-002 §9 实施（golden `evidence_expectations` 标注 6–8 份、前后对比、Mock/获准后真实双模式时延/token 实测）；S4 签收前 S5 冻结；不 push、不读/改 `.env`、不触碰 8000 进程、不启动 M4/M5。
