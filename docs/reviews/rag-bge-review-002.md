# 真实 RAG 候选-2 独立窄复评报告 — task-17（rag-bge-review-002）

- 评审身份：`evaluator-2`（独立蓝军，独立于 coder-2 / Lead-2 门禁）
- 评审日期：2026-12-20
- 评审对象：`rag-bge-candidate-2`（附注标签 `rag-bge-candidate-2` 对象 `9a6ce7e86cd725bc0727dc264004781e7de340c5` → commit `c551dd3c8d40e20ffc7ef818539bf0e8bf15d90b`，父 `6d18796`）；旧标签 `rag-bge-candidate-1` 解引用仍为 `4b0cf61`（未移动）。
- 基线环境：HEAD `ec7225d60592894d02e5be042fa8c76162d819c4` 仅比 `c551dd3` 多 Lead-2 取证报告 `docs/reviews/rag-bge-smoke-002.md`（代码一致）；评审开始时工作树 clean。
- 允许写入：仅本报告 `docs/reviews/rag-bge-review-002.md`。未修改业务代码/测试/配置/Prompt/README/MODULE_DESIGN/docs/assets 的 smoke JSON；未读 `.env`（探针将 `load_settings` 重定向到 `_eval_tmp/no.env`，模型/环境变量由进程 env 提供）；未 push/打 tag/改 history；未下载模型、未装依赖、未联网。临时物 `_eval_tmp/` 与哨兵集合已在结束时清理。
- 复验方式：本报告全部判定来自 `evaluator-2` 本轮独立运行（离线门禁、真实 ModelScope 完整 BGE-M3 + BGE-Reranker-Large + 真实 Milvus smoke 两次独立进程、stub 运行期降级探针、真实 Milvus 查询编码失败探针、并发探针、HF 缺头与 ModelScope 完整模型两套应用层全链路探针）；Lead-2 的 `rag-bge-smoke-002.md` 仅作对照，不作判定依据。
- 结论词表：`通过` / `未通过` / `变更请求` / `非阻塞发现` / `未验收`。

## 一、结论摘要

**总体结论：`通过`（P0 = 0，P1 = 0；原候选-1 的 P0-RAG-01/02/03 与 P1-RAG-01/02 全部关闭；D-RAG-01..06 全部满足；smoke-002 §4 两条观察项均判定为非阻塞）。建议签收 `rag-bge-candidate-2` 并按 Lead-2 计划放行 task-14；最终签收由 Lead-2 / 用户决定。**

| 维度 | 结论 | 关键证据 |
| --- | --- | --- |
| 独立离线门禁 | `通过` | full×2 513 passed；m0 322 / m1 86 / m2 63 / m3 11；RAG 四文件 43 passed；golden strict、check_docs PASS |
| D-RAG-01 模型完整性 / 不得冒充 BGE-M3 | `通过` | 10/10 缺文件校验在构造期抛错且 loader 未调用；缺 sparse/colbert 负例显式 hash 降级；完整目录稀疏非空且跨进程完全一致 |
| D-RAG-02 运行期失败显式降级 | `通过` | 文档/查询编码失败与空返回均返回非空 hits、degraded=true、双 hash、原因明确；重排失败维持 formula 降级 |
| D-RAG-03 降级产品链路可观察 | `通过` | health / decision / question-set / report / export / 持久化 3 列均带 rag_status；HF 缺头全链路显式 degraded 双 hash 与缺失文件原因 |
| D-RAG-04 并发安全 | `通过` | 本地 store 4 读者×30 + 3 写者×20：0 异常、70/70；真实 Milvus 临时集合 4×5 + 3×4：0 异常、22/22 |
| D-RAG-05 smoke 门禁修正 | `通过` | 字段错标修正；query 维度真实断言 1024；sparse 非零/跨进程检查；12/12 checks 全 true |
| D-RAG-06 P2 处置 | `通过` | conftest 显式空值隔离实测有效；缓存 `>=4096` 已改；filters 限制与性能已披露；两份设计文档待 Lead-2 审后修订（非阻塞跟踪） |

## 二、D-RAG-01..06 证据矩阵（evaluator-2 本轮独立执行）

| 规则来源 | 对应文件/产物/代码区域 | 验证方法 | 实际观察结果 | 结论 |
| --- | --- | --- | --- | --- |
| D-RAG-01（原 P0-RAG-01） | `app/services/rag_models.py:40-55,121-186`；ModelScope BGE-M3 `D:/ai_models/modelscope_cache/models/BAAI--bge-m3/snapshots/master`；HF 快照 `.../models--BAAI--bge-m3/snapshots/5617a9f...` | 核对模型目录与权限文件；`_eval_tmp/probe_models.py` 构造 10 个缺文件目录；缺 sparse 目录走 `build_knowledge_retriever`；smoke 两次独立进程 + 7 项负例 + 跨进程稀疏子进程 | ModelScope BGE-M3：sparse 3516B / colbert 2,100,674B / weights 2,271,145,830B，missing `[]`；HF：sparse/colbert false，missing `["sparse_linear.pt","colbert_linear.pt"]`。10/10 缺文件用例（m3：pytorch_model.bin/config.json/tokenizer.json/sentencepiece.bpe.model/sparse_linear.pt/colbert_linear.pt；reranker：model.safetensors/config.json/tokenizer.json/sentencepiece.bpe.model）全部 `raised=true`、`loader_called=false`、错误含缺失文件名。缺 sparse 目录：调用计数 `{"m3":0,"rr":0}`，info `backend=local_seed, degraded=true, emb=hash, rr=hash`，reason 含 `sparse_linear.pt`。smoke `missing_sparse_linear_pt` / `missing_colbert_linear_pt` 均 `check_passed=true` 且 hash 64 | `通过` |
| D-RAG-01 真实稀疏能力（候选-1 主症） | `scripts/rag_real_smoke.py`；`_eval_tmp/smoke_run1.json`、`smoke_run2.json` | 两次独立进程真实 smoke（ModelScope 完整目录 + reranker + Milvus `recruit_knowledge_v1`，legacy run1 先 64 后重建，run2 复用）；解析 cross_process 子进程 facts | run1 12/12、run2 11/11 checks 全 true。query `dense_dim=1024, sparse_tokens=14, weight_sum=2.577166, digest=9c010f6abd08ae6c`；docs 前三条 `65/57/58` tokens（权重和 7.038707/6.529446/6.620463）；cross_process 2 次子进程 rc=0、facts 相等、`main==cross=true`；run1 与 run2 的 `sparse.main_process` 与 hits 完全相等 → 稀疏非零、确定、可复现 | `通过` |
| D-RAG-02（原 P0-RAG-02） | `app/services/knowledge.py` `_resolve_model_providers` / `build_knowledge_retriever`；`_eval_tmp/probe_models.py` | stub `load_bge_providers` 返回可控 embedder/reranker：正常、doc 编码失败、query 编码失败、query 空返回、rerank 失败；另在真实 Milvus 临时集合 `eval_t17_qfail` 上做 stubbed 查询编码失败 | `ok`：bge-m3 + bge-reranker-large、hits 3 均 rerank。`doc_fail`：返回本地种子 hash 64，`degraded=true, emb=hash, rr=hash`，reason 含“BGE 文档编码失败，降级哈希 64 维…非 BGE-M3”，hits 3 formula。`query_fail`：hits 3、双 hash、degraded=true、reason 含“BGE 查询编码失败，降级哈希 64 维检索…”，不再抛异常。`query_empty`：同口径 reason 含 `KnowledgeError: BGE 查询编码返回空稠密向量`。`rerank_fail`：`emb=bge-m3, rr=hash`、degraded=true、formula。真实 Milvus 路径查询编码失败：返回 3 条非空 hits，`degraded=true, emb=hash, rr=hash`，reason 明确；counters 正确 | `通过` |
| D-RAG-03（原 P0-RAG-03） | `app/services/knowledge.py:83-153,1426,1484,1502,1518,1638,1673,1695,2096,2118,2122`；`app/engine/graph.py:1166-1230,1279-1281,1356-1358,1384,1406-1408`；`app/api/app.py:260,279,296-298,341-343,422-426,701,1028-1043,1050`；README:287,343,501,595,615 | 应用层全链路探针 `_eval_tmp/probe_app_rag.py` 两套：HF 缺头（显式拒绝）+ ModelScope 完整（真实 BGE/Milvus），读取 health、screening create、report(before/after)、decision、question-set、export、DB 3 列、health_after | HF 缺头（`app_hf.json`）：health/screening/report 初始为显式默认（built=false、hash/hash、degraded=true、reason“尚未构建”）；decision 后 health、decision、qset summary/detail、report、report_field、export md 全部 `degraded=true, emb=hash, rr=hash`，reason 含“BGE 模型加载失败…缺少必需文件: sparse_linear.pt, colbert_linear.pt…HF 快照缺这两个文件不得用于真实路径”；持久化 `screening_runs.final_payload_json` / `question_sets.question_set_json` / `outbox.payload_json` 含 rag_status。真实 ModelScope（`app_real.json`）：decision 后同一组 7 个视图全部 `backend=milvus, degraded=false, emb=bge-m3, rr=bge-reranker-large, indexed_count=10, reference_count=3`；export md 含 `rag_status: backend=milvus degraded=False embedding_backend=bge-m3 reranker_backend=bge-reranker-large`；health_initial 294.6ms 未加载重模型（built=false），未触发模型加载 | `通过` |
| D-RAG-04（原 P1-RAG-01） | `app/services/knowledge.py:66-73,733-734,965-966`（LocalSeedVectorStore / MilvusVectorStore RLock + 快照）；`tests/test_rag_resilience.py:369,411` | 独立并发探针 `_eval_tmp/probe_concurrency.py`：本地 store 4 读者×30 + 3 写者×20（初始 10 合成 chunk）；真实 Milvus 临时集合 `eval_t17_conc`（64 维 hash）4 读者×5 + 3 写者×4（初始 10），并发结束读取 post_hits 后 drop | 本地：errors `[]`、alive `[]`、read_count 120、hits min/max 3/3、read_zero_hits 0、write_count 60、final_count 70=expected、final_ok=true、post_hits 3。Milvus 真实集合：errors `[]`、alive `[]`、read_count 20、hits 3/3、zero 0、write_count 12、final 22=expected、final_ok=true、collection_action=created、post_hits 3。候选-1 复现的 `RuntimeError: dictionary changed size during iteration` 不再出现；`test_rag_resilience.py` 并发测试纳入 43 passed | `通过` |
| D-RAG-05（原 P1-RAG-02） | `scripts/rag_real_smoke.py:665,797-823,806-812`；smoke run1/run2 | 读取脚本修改点；核对两次真实 smoke 的 checks 与 JSON | `search_reranker_backend` 取 `old_result.reranker_backend`（:665）；`hits_reranked_by_real_bge` 校验全部 hits `rerank_mode==BGE_RERANKER_BACKEND`、分数 ∈[0,1]、`score==rerank_score`；`query_encoded_1024_dim` 校验全部 `query_dense_dims == 1024`；`sparse_weights_non_zero` 校验 doc/query 稀疏非零与稀疏分；smoke 12/12（run1）与 11/11（run2）全 true，稀疏全零/随机不再可能假绿；7 项负例全 `check_passed=true` | `通过` |
| D-RAG-06（P2 处置） | `tests/conftest.py` 显式空值；`rag_models.py:315-317` 缓存 `>=4096`；README 已知限制/性能；`docs/MODULE_DESIGN.md`、`docs/PROJECT_PLAN.md` | 子进程先导出 `LLM_MODE=real/LLM_API_KEY=sk-probe-key/BGE_M3_MODEL_PATH=/probe/m3/.../MIANSHIYA_ENABLED=true` 等再导入 conftest + `load_settings(no.env)`；核对缓存行；grep README/设计文档 | conftest 将 export 的 `BGE_M3_MODEL_PATH/BGE_RERANKER_PATH/EMBEDDING_DEVICE/MILVUS_URI/MILVUS_COLLECTION/MIANSHIYA_ENABLED/LLM_MODE/LLM_API_KEY/MINIO/REDIS` 全部置 `""`，`load_settings` 得 `llm_mode=mock, api_key="", bge=null/null, device=cpu, milvus=null, mianshiya=false`。缓存已改 `>=4096`。`.env.example:26-28` 仍含 `BGE_M3_MODEL_PATH=`、`BGE_RERANKER_PATH=`、`EMBEDDING_DEVICE=cpu`，且 `git diff 4b0cf61 c551dd3 -- .env.example` 为空（候选-1→候选-2 未被改动）。README:287,343,615 如实披露 filters `skills`/未知键未下推、大语料候选上限、CPU 耗时（模型加载约 11–16s、构建 7.3–8.7s、查询 6.9–7.2s、应用决策 34.9s）。`MODULE_DESIGN.md:75,154,160,463,486`、`PROJECT_PLAN.md:22,310,416,515` 仍残留 `hybrid_search`/`Chroma` 旧口径 → 按 D-RAG-06 由 Lead-2 在通过后修订，本轮记跟踪项（不阻塞） | `通过`（文档修订为跟踪项） |

## 三、独立离线门禁复跑（`_eval_tmp/run_gate.sh`，工作树 clean，TMP 指向 `_eval_tmp`）

| 门禁 | 命令/范围 | 实际观察 | 结论 |
| --- | --- | --- | --- |
| compileall | `python -m compileall -q app scripts tests` | rc=0 | `通过` |
| 全量 pytest #1 | `python -m pytest -o addopts="" -q` | **513 passed, 1 warning in 128.21s**（0 failed/skipped） | `通过` |
| 全量 pytest #2 | 同上 | **513 passed, 1 warning in 138.33s** | `通过` |
| m0_contract | `-m m0_contract` | **322 passed, 191 deselected in 64.49s** | `通过` |
| m1_contract | `-m m1_contract` | **86 passed, 427 deselected, 1 warning in 23.43s** | `通过` |
| m2_contract | `-m m2_contract` | **63 passed, 450 deselected in 65.71s** | `通过` |
| m3_contract | `-m m3_contract` | **11 passed, 502 deselected in 7.44s** | `通过` |
| RAG 四文件 | `tests/test_rag_bge.py tests/test_m1_rag.py tests/test_rag_resilience.py tests/test_rag_status_api.py` | **43 passed in 3.12s**（较候选-1 的 30 条新增 13 条：负例/并发/可观察） | `通过` |
| golden strict | `scripts/validate_golden.py --strict` | `GOLDEN VALIDATION PASSED (strict=True): 3 JD / 36 resumes / categories 11/11 / injections=2 / pii_hits=0 / errors=0` | `通过` |
| check_docs | `scripts/check_docs_consistency.py` | `PASS: 6 份文档口径一致（禁止残留 0；冻结口径齐全；README 本地链接全部存在）` | `通过` |

## 四、独立真实 smoke、集合重建与哨兵保护

- 执行：`_eval_tmp/run_smoke.sh`（ModelScope 完整 BGE-M3 + BGE-Reranker-Large + `EMBEDDING_DEVICE=cpu` + Milvus `recruit_knowledge_v1`；`--json-out` 均写 `_eval_tmp/`，不触碰入库 `docs/assets/m3/task13-rag-real-smoke.json`）。
- 哨兵保护：smoke 前创建独立集合 `eval_t17_sentinel`（dim 64, row 0）；run1（legacy 64→1024 重建）中段与 run2 后两次 `state` 均显示哨兵仍在且 dim 64；只有 `recruit_knowledge_v1` 被重建。结束后哨兵已 drop，Milvus 仅剩 `recruit_knowledge_v1`（dim 1024, row 10）。
- run1（`_eval_tmp/smoke_run1.json`）：`passed=true`，12/12 checks true；`collection.before dim64/row10 → collection_action=recreated, dim_before=64, dim_after=1024`，after_build/after_search 均 10 行；`store_info={backend:milvus, fallback:false, degraded:false, emb:bge-m3, rr:bge-reranker-large, indexed_count:10}`；hits：`seed:seed-s05` score/rerank 0.01778（dense 0.592295 / sparse 0.176402）、`seed:seed-s06` 0.004884（0.516648 / 0.038078）、`seed:seed-s10` 0.001881（0.464902 / 0.017492），均 `rerank_mode=bge-reranker-large`；cliff `cutoff_at=3`（第 3 与第 4 名 gap=0.0012，rel=64.3%，阈值 abs 0.5 / rel 25%，保留 3 条），candidate_count=10，kept=3；timings_ms：model_load 16252.72、build_and_index 8714.2、search_total 7228.5、embed_documents 6898.28、embed_query 260.81、rerank 6917.11。
- run2（`_eval_tmp/smoke_run2.json`，无 legacy 开关）：`passed=true`，11/11 checks true；`collection_action=reused, dim_before=dim_after=1024`，before/after 10 行；hits 与 sparse main 与 run1 完全相等；timings_ms：model_load 11092.92、build_and_index 7298.67、search_total 6874.27、rerank 6580.77；7 项负例全部 `check_passed=true`（no_bge_configured、model_path_missing、cuda_unavailable、missing_sparse_linear_pt、missing_colbert_linear_pt、runtime_doc_encode_failure、runtime_query_encode_failure）。
- 说明：与 Lead-2 `rag-bge-smoke-002.md` 数值（513 passed、12/12、hits/sparse/digest、7 负例）逐项一致，但以上均为 evaluator-2 本轮独立跑出。

## 五、smoke-002 §4 两条观察项判定

| # | 观察项 | evaluator-2 判定 | 依据 |
| --- | --- | --- | --- |
| 1 | `app/engine/graph.py:1170` `question_gen` 的参考检索未传 `settings`/`retriever`，`app/services/knowledge.py` 回退 `load_settings()`（进程 env/.env） | **非阻塞**（既有设计模式，非候选-2 引入） | 代码核对确认 `graph.py:1170` 调用与 `reference_search_for_question` 回退路径为 M1 以来既有形态；生产 `create_app(load_settings())` 与进程 env 同源。本轮探针把 `load_settings` 重定向到 `_eval_tmp/no.env` 后仅靠进程 env 仍得到真实 bge-m3/Milvus 结果，且 conftest 空值隔离已覆盖测试场景（D-RAG-06）。建议后续在 state/deps 传递 settings 或 retriever（P2 改进），不影响 D-RAG-01..06 验收 |
| 2 | 报告早于出题检索时 `rag_status` 展示默认“尚未构建”显式降级值 | **非阻塞**（fail-closed，不冒充 BGE-M3） | 本轮两套应用探针：health_initial/screening/report_before_decision 均为 `built=false, backend=local_seed, degraded=true, emb=hash, rr=hash, reason="知识库检索器尚未构建，按显式降级口径展示…"`，无虚假 `bge-m3`；decision 后 decision/qset_summary/qset_detail/report/report_field/health_after/export 全部刷新为真实 `milvus/bge-m3/bge-reranker-large/degraded=false`（ModelScope）或显式 hash 降级（HF 缺头）。报告视图 `app.py:1028-1043` 在题单完成后已回填真实状态。符合 D-RAG-03 意图；建议 README/报告注明“出题前为未构建默认值” |

**附加非阻塞观察（OBS，不阻断）**
- `OBS-1`：真实 Milvus 主路径“查询编码失败”时 `retrieval result.backend` 仍为 `"milvus"`、`last_status.fallback=false`，而 `degraded=true, emb=hash, rr=hash`、reason 明确、返回 3 条非空 hits（因哈希查询对 1024 维 BGE 镜像打分全 0，命中按回退顺序、dense/sparse 分均为 0.0、formula）。满足 D-RAG-02 字面口径（显式降级+原因+双 hash+非空），但 `backend/fallback` 字段语义有轻微歧义，建议后续统一为可区分“Milvus 检索路径内降级哈希”的值；记 P2 非阻塞。
- `OBS-2`：`docs/MODULE_DESIGN.md`、`docs/PROJECT_PLAN.md` 仍残留旧 RAG 口径（`hybrid_search`/Chroma），按 D-RAG-06 由 Lead-2 在本复评通过后统一修订；跟踪项，非阻塞。
- `OBS-3`（沿用 P2-RAG-01）：`skills`/未知 filter key 未下推 Milvus、候选上限 `max(top_k*3,20)` 在大语料下存在漏召回风险；README:615 已披露，当前 10 条库 filters 实测正确；非阻塞。
- `OBS-4`：性能实测（CPU）：模型加载 11–16s、构建 7.3–8.7s、单次查询 6.9–7.2s（重排约 6.6–6.9s）、应用层通过决策总耗时 34.9s；README:615 口径一致；非阻断但需在演示/性能预期中披露。

## 六、未验收边界（不得视为通过）

1. 真实 LLM 全链路、真实外部服务（飞书/云端对象存储等）、M4 看板、演示视频、生产部署/压测（沿用 M3 未验收边界）。
2. 真实 CUDA/GPU 路径（本机 CPU；`cuda` 不可用负例已由 smoke/单测覆盖，但真 GPU 加载/精度/性能未验收）。
3. 真实联网下载模型；HF 快照补头操作未执行（按约束未联网）。
4. 超长查询（>512/8192 token）、特殊字符查询的真实 BGE-M3 行为未独立运行。
5. 大语料（>20 候选）ANN 召回与 `skills`/未知 filter 的 post-filter 漏召回未实测；Milvus 宕机/重启/主从切换期间的真实回退未验收。
6. 多进程/多 worker 部署的跨进程并发、长驻服务多轮查询的资源释放/内存压力未验收（本报告并发探针为单进程多线程，覆盖 RLock 语义）。
7. 浏览器真实渲染/移动端未重跑（本轮无前端改动）；`_eval_tmp` 外的签收证据/前端 E2E 沿用 M3 既有证据边界。
8. `docs/MODULE_DESIGN.md`、`docs/PROJECT_PLAN.md` 的 RAG 口径修订尚未发生（Lead-2 审后执行），修订后需再做一次 `check_docs`（跟踪）。

## 七、签收建议与交账

- 候选 `rag-bge-candidate-2`（`c551dd3`）：**通过（P0=0，P1=0）**。原候选-1 的 P0-RAG-01/02/03 与 P1-RAG-01/02 均经独立复验关闭；D-RAG-01..06 全部通过；两条观察项与附加 OBS 均为非阻塞。建议 Lead-2 签收并放行 task-14（批次 B 修复按 `docs/reviews/fresh-eval-fix-plan-001.md` 执行），随后按 D-RAG-06 更新 `MODULE_DESIGN.md`/`PROJECT_PLAN.md` 并复跑 `check_docs`。
- 清理与基线状态：哨兵集合 `eval_t17_sentinel` 已 drop；临时集合 `eval_t17_qfail`/`eval_t17_conc` 已 drop；Milvus 仅保留 `recruit_knowledge_v1`（dim 1024, row 10）；`_eval_tmp/` 已清理；工作树仅新增本报告（未提交）。
- 证据位置：本报告逐项引用本轮 `_eval_tmp/` 探针与 JSON 原始数值（按约束已清理，关键数字写入本报告）；未触碰入库 `docs/assets/m3/` 证据文件。
- **evaluator-2 交账**：目标 = task-17 候选-2 RAG 窄复评；结果 = `通过`（P0=0 / P1=0，原 5 项阻断全关闭，D-RAG-01..06 全通过，2 条观察项非阻塞）；未运行/未验证项已列 `未验收`；最终签收由 Lead-2 / 用户决定。
