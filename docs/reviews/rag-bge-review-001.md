# 真实 RAG（BGE-M3 / BGE-Reranker-Large / Milvus）独立复评报告 — task-15

- 评审身份：`evaluator-2`（继任蓝军，独立于 coder-2 / Lead-2 门禁）
- 评审日期：2026-12-20
- 评审对象：task-13 真实 RAG 候选，附注标签 `rag-bge-candidate-1`（tag 对象 `0a1a8b0` → commit `4b0cf61`，代码基线）；HEAD `587519c` 仅比基线多 `docs/reviews/rag-bge-smoke-001.md`；`git diff 4b0cf61 HEAD` 仅该文件；评审开始时工作树 clean，未 push。
- 允许写入：仅本报告 `docs/reviews/rag-bge-review-001.md`。未修改业务代码/测试/配置/Prompt/pyproject/README/MODULE_DESIGN/docs/*.html；未读 `.env`；未 push/打 tag/改 history；未安装依赖、未联网。
- 复验方式：本报告全部 `通过`/`未通过` 结论来自 `evaluator-2` 本轮独立运行（pytest、门禁脚本、真实 Milvus + 真实模型 smoke、定向探针）；未采信 coder-2 / Lead-2 既有结论作为判定依据（仅作对照）。
- 结论词表：`通过` / `未通过` / `变更请求` / `非阻塞发现` / `未验收`。

## 一、结论摘要

**总体结论：`未通过`（P0 = 3，P1 = 2，P2 = 5；候选 `rag-bge-candidate-1` 不建议签收，需修复 P0 后重新提交并复评）。**

| 项 | 结果 |
| --- | --- |
| 独立门禁复跑 | `通过`（全量 500 passed；m0 322 / m1 86 / m2 63 / m3_contract 11 / rag 30；golden strict、check_docs 均 PASS） |
| 真实链路基本可用性 | 重建仅限本集合、二次启动幂等、filters、cliff、rerank 真实排序：`通过` |
| P0 真实 BGE-M3 完整性 | `未通过`：HF 快照模型目录缺 `sparse_linear.pt`/`colbert_linear.pt`，FlagEmbedding 静默随机初始化稀疏头；sparse 通道跨进程不可复现/可全零，仍报告 `embedding_backend=bge-m3, degraded=false`（P0-RAG-01） |
| P0 运行期失败降级 | `未通过`：加载成功后运行期文档/查询编码失败不降级为 hash，异常抛出或在参考入口被吞为空参考，无 degraded/reason/backends=hash（P0-RAG-02） |
| P0 降级可观察 | `未通过`：`reference_hits_for_question` 丢弃 `build_knowledge_retriever` 与 `build_reference_source` 的 info；参考结果仅 7 个字段、报告/API/health 无 degraded/backends 字段，仅服务端日志 warning（P0-RAG-03） |
| 并发健壮性 | `变更请求`（P1-RAG-01：实测 `RuntimeError: dictionary changed size during iteration`） |
| 证据脚本门禁强度 | `变更请求`（P1-RAG-02：smoke 脚本字段错标 + `query_encoded_1024_dim` 检查空转，未能拦截 P0-RAG-01） |

## 二、基线与环境核对

| 项 | 实际观察 | 判定 |
| --- | --- | --- |
| 代码基线 | `git rev-parse HEAD` = `587519c`；`rag-bge-candidate-1` 解引用 = `4b0cf61`；`587519c` 相对 `4b0cf61` 仅新增 `docs/reviews/rag-bge-smoke-001.md`（1 file, 75 insertions） | `通过` |
| 候选真实实现 | 相对 M3 签收 `3ec46ef`，`4b0cf61` 含 13 个文件改动（+3622/-72）：`app/services/rag_models.py`、`app/services/knowledge.py`、`app/core/settings.py`、`config/settings.yaml`、`scripts/rag_real_smoke.py`、`tests/test_rag_bge.py`、`tests/conftest.py`、README、证据与审计文档等 | `通过` |
| 工作树 | 评审开始 `git status --short` 为空；评审中仅新增本报告与临时目录 `_eval_tmp/`（结束时清理） | `通过` |
| 运行环境 | Windows；`.venv/Scripts/python.exe` 3.12.11；Milvus `http://localhost:19530`，容器 `recruit-milvus`/`recruit-redis`/`recruit-minio` healthy；已有集合 `recruit_knowledge_v1`（1024 维，10 条） | `通过` |
| 模型目录（task-15 指定 HF 路径） | `C:/Users/23326/.cache/huggingface/hub/models--BAAI--bge-m3/snapshots/5617a9f61b028005a4858fdac845db406aefb181` 含 `config.json`、`pytorch_model.bin`(2271145830B)、tokenizer/sentencepiece 等，**缺 `sparse_linear.pt` 与 `colbert_linear.pt`** | `未通过`（见 P0-RAG-01） |
| 备用模型目录（task-15 指定 ModelScope 路径） | `D:/ai_models/modelscope_cache/models/BAAI--bge-m3/snapshots/master` 含 `sparse_linear.pt`(3516B) 与 `colbert_linear.pt`(2100674B)，其余权重/tokenizer 同 HF 快照 | `通过` |

> 说明：Lead-2 的 `rag-bge-smoke-001.md` 使用 HF 路径跑出的 `passed=true` 与本报告 P0-RAG-01 冲突；根因与复现见 §四。

## 三、独立门禁复跑（evaluator-2 本轮实际执行）

| 验证项 | 命令/范围（临时目录 `TMPDIR/TMP/TEMP=_eval_tmp`） | 实际观察 | 判定 |
| --- | --- | --- | --- |
| 全量 pytest | `.venv/Scripts/python.exe -m pytest`（后台 job `bash-0108159878b04869`） | **500 passed, 1 warning in 115.78s**，exit 0 | `通过` |
| m0 契约/服务 | pytest（gate job `bash-e43cfe3d417f4a9a` 分组执行） | **322 passed, 178 deselected in 49.69s** | `通过` |
| m1 | 同上 | **86 passed** | `通过` |
| m2 | 同上 | **63 passed** | `通过` |
| m3_contract | 同上 | **11 passed** | `通过` |
| RAG 定向 | 同上（`tests/test_rag_bge.py` + `tests/test_m1_rag.py`） | **30 passed** | `通过` |
| golden strict | `scripts/validate_golden.py --strict`（gate job） | PASS | `通过` |
| check_docs | `scripts/check_docs_consistency.py`（gate job） | PASS | `通过` |

> 门禁通过不代表真实链路通过：P0-RAG-01/02/03 不在现有 30 条 RAG 测试与 smoke 断言覆盖范围内（见 §五、§六）。

## 四、重点 P0 逐项证据矩阵

| # | 要求（来源：task-15 验收重点 · P0） | 验证方式（evaluator-2 本轮执行） | 实际观察 | 判定 |
| --- | --- | --- | --- | --- |
| 1 | 不得冒充 BGE-M3：模型缺失/加载或运行失败必须显式 degraded+原因+backends=hash；稀疏/稠密必须是真实 BGE-M3 能力 | 检查模型目录文件；阅读 FlagEmbedding 稀疏头加载源码；运行 `probe_m3_raw.py`、`probe_embedder_sparse.py`（HF 路径，进程 A/B）、`debug_sparse.py`、`debug_sparse2.py`、`smoke_run1/2/3`；对照 ModelScope 目录两进程 `probe_embedder_sparse.py` | **HF 路径下 sparse 通道随机**：同一 query/10 篇 seed，进程间 sparse 计数/得分不同或全零（详见 4.1）；`store_info`/`search` 仍返回 `embedding_backend=bge-m3, reranker_backend=bge-reranker-large, degraded=false`。ModelScope 完整目录下两进程 sparse 完全一致（doc 计数 `[65,57,58,57,70,76,66,68,82,80]`、query 14 tokens 完全相同），证明是缺 `sparse_linear.pt` 被随机初始化而非模型推理本身随机 | `未通过` |
| 2 | 加载成功后运行期失败也必须显式 degraded+原因+backends=hash | `probe_runtime_degrade.py`（stub `load_bge_providers` 返回 bge-m3 桩：A 加载失败；B 文档编码运行期失败；C 查询编码运行期失败；D 重排运行期失败） | A 加载失败：`degraded=true, emb=hash, rr=hash`、reason 明确（符合）；D 重排失败：`degraded=true, rr=hash`、reason 明确、formula 重排（符合）；**B 文档编码失败：`build_knowledge_retriever` 直接抛 `RagModelError`，无降级**；**C 查询编码失败：`search` 抛 `RagModelError`；经 `reference_hits_for_question` 后返回 `[]`，无 degraded/backends 字段**（见 4.2） | `未通过` |
| 3 | 降级不可静默：BGE 降级时信息/报告/接口可观察 | 阅读 `app/services/knowledge.py` 参考链路；`probe_runtime_degrade.py` 用例 A/C 检查 `reference_hits_for_question` 返回；grep `app/` 中 `embedding_backend/reranker_backend/degraded` 使用点 | `reference_hits_for_question` 在 `knowledge.py:1782` 丢弃 `build_knowledge_retriever` 的 `info`，`knowledge.py:1784` 丢弃 `build_reference_source` 的 `info`；`LocalBankReferenceSource` → `ReferenceItem` 仅 `source/source_question_id/title/tags/difficulty/url/score` 7 字段；实测 A 加载失败降级时产品入口仍返回 5 条参考、`reference_entry_exposes_degraded=false`；`app/` 除 `knowledge.py` 外无任何接口/报告字段承接 degraded/backends（`app/engine/graph.py:1168` 仅取 `ref_hits` 列表）；仅日志出现 3 条 WARNING | `未通过` |
| 4 | 真实 BGE-M3 检索命中与重排分合理：查询 1024 维、稀疏进入 RRF、重排分排序、cliff、filters（doc_type/status/question_id/job_family）、published 不回退 | `probe_real_filters2.py`（**ModelScope 完整模型目录** + 真实 Milvus `recruit_knowledge_v1`，10 条 seed）；`probe_cliff.py`（cliff 边界）；smoke run1–3 | 完整模型下：`query_dense_dim=1024`、`query_sparse_n=14`、`mirror_sparse_nonempty=10`、`degraded=false`；命中 `seed:seed-s05/s06/s10`，rerank 分 `0.01778/0.004884/0.001881`；filters 8 组全部语义正确（见 4.4）；cliff 边界用例全部符合设计（见 4.5）。**但在候选默认 HF 路径下 sparse 通道随机/全零（hits `sparse_score=0.0` 或跨进程漂移），"稀疏向量进入 RRF"不成立真实 BGE-M3 语义** | `未通过`（依赖 P0-RAG-01 修复；完整模型目录下子项 `通过`） |
| 5 | Milvus 维度不兼容重建仅限本应用集合、重建后 10 条可见 | 先创建哨兵集合 `eval_t15_sentinel`（dim 64，独立数据）；`smoke_run1`（`--seed-legacy-hash-first`，先 64 维集合再真实构建）；前后 `collections/list` 与 `describe` | 重建前：`recruit_knowledge_v1` dim 64/10 行、`eval_t15_sentinel` 存在；重建后：`recruit_knowledge_v1` dim 1024/10 行、`eval_t15_sentinel` 仍存在且 describe 仍为 dim 64；`collection_action=recreated, dim_before=64, dim_after=1024`；列表两次均含两集合 | `通过` |
| 6 | 二次启动幂等（dim 已是 1024 应 unchanged/reused） | `smoke_run2`（不带 `--seed-legacy-hash-first`，紧接 run1 后） | `collection_action=reused, dim_before=1024, dim_after=1024`；before/after 均 1024/10 行；`recreated` 未重复出现；`build_ms=8396.31` | `通过` |
| 7 | 重建后 10 条可见 | smoke run1 after_build/after_search；`probe_real_filters2` | run1：`row_count` before 10 → after_build 10（dim 1024）→ after_search 10；filters 探针 `indexed_count=10`、`mirror_n=10` | `通过` |

### 4.1 P0-RAG-01：sparse 头随机初始化根因与复现

**根因（源码证据）**
- `app/services/rag_models.py:33`：`_M3_WEIGHT_FILES = ("pytorch_model.bin", "model.safetensors")`；`:102-113` `describe_model_files`、`:205` `BGE_M3Embedder.__init__` 仅用该白名单校验主权重；`:366-393` `load_bge_providers` 只做目录/主权重大致校验 + warmup，**完全不检查 `sparse_linear.pt` / `colbert_linear.pt`**。
- FlagEmbedding 安装源码 `.venv/Lib/site-packages/FlagEmbedding/finetune/embedder/encoder_only/m3/runner.py:77-97`：构造 `colbert_linear` 与 `sparse_linear=torch.nn.Linear(hidden,1)` 后：
  - `if os.path.exists(colbert_model_path) and os.path.exists(sparse_model_path):` 才 `load_state_dict`；
  - `else: logger.info('The parameters of colbert_linear and sparse linear is new initialize. Make sure the model is loaded for training, not inferencing')`。
- `modeling.py:128`：`token_weights = torch.relu(self.sparse_linear(hidden_state))`。稀疏头随机初始化 → 每进程随机权重 → 词权重集合/是否过 ReLU 随进程变化；`colbert` 虽未启用（`return_colbert_vecs=False`），但其存在是 FlagEmbedding 加载 sparse 头的先决条件。
- 该提示为 `logger.info`，默认日志级别下未出现在 smoke stderr；app 也未捕获/识别。

**实测证据（同一 query `LangGraph 多步 Agent 工作流如何编排与恢复？`，同一 10 篇 seed 文本）**

| 运行（均使用 task-15 指定 HF 快照路径） | 观察 | 说明 |
| --- | --- | --- |
| `probe_m3_raw.py` 原生 `BGEM3FlagModel` 单进程 batch16 两次 + batch1 | doc 稀疏 token 数两次完全一致：`[67,74,72,82,95,105,86,82,114,92]`，全部 >0；s01 等权重合计 29.96–80.70 | 单进程内确定性，不代表跨进程正确 |
| `probe_embedder_sparse.py` 另一进程经 `load_bge_providers` | doc 稀疏计数 `[67,43,72,12,95,89,78,76,110,92]`（与本文件 raw 进程不同）；同进程两次相同；`q_sparse_n=5` | 随机稀疏头随进程变化 |
| `probe_embedder_sparse.py` HF 路径（另一次进程） | `q_sparse_n=5`；`doc_sparse_n` 再次不同（`[67,43,72,12,95,89,78,76,110,92]` 为其中一次） | query 稀疏 token 集也随之变化 |
| `debug_sparse.py`（legacy 64 重建后直连） | hits `sparse_score = 0.241341 / 0.109076 / 0.048589`；`mirror_sparse_nonempty=10`；前 3 长度 `[68,74,69]`；`q_sparse_n=4` | 非零但随机 |
| `debug_sparse2.py`（清缓存+Timed 包装） | hits `sparse_score` **全 0.0**；`mirror_sparse_nonempty=6`；长度 `[3,4,0]`；`q_sparse_n=3`（keys 15786/54603/32）；手动 `sparse_dot=0.0` | 稀疏通道完全失效 |
| `smoke_run1`（legacy 64→1024 重建） | `passed=true`（9/9 checks）；hits s05/s06/s10 rerank 分 `0.01778/0.004884/0.001881`，但 `sparse_score` 全 **0.0** | 门禁仍假绿 |
| `smoke_run2`（复用 1024 集合） | `passed=true`；`sparse_score = 0.536606 / 0.022558 / 0.057587`（与 run1/run3 不同） | 同一候选证据不可复现 |
| `smoke_run3_legacy`（再次 legacy 重建） | `passed=true`（9/9）；hits `sparse_score` 全 **0.0** | 再次全零 |
| **对照**：ModelScope 完整目录（含 `sparse_linear.pt`+`colbert_linear.pt`）两次独立进程 `probe_embedder_sparse.py` | 两次 doc 稀疏计数完全相同 `[65,57,58,57,70,76,66,68,82,80]`；`q_sparse_n=14` 且 14 个 token 权重 dict 完全一致；`raw_q_n=14` | 补齐文件后稀疏通道真实且跨进程确定 |

**影响**：候选代码与报告把 HF 路径称作真实 BGE-M3 并输出 `embedding_backend=bge-m3, degraded=false`，但其中稀疏检索（RRF 的一路输入、词权重匹配）由随机初始化线性头产生，属于"冒充 BGE-M3 稀疏能力"且不可复现；同时现有 smoke 与 30 条 RAG 测试全部无法发现。

**建议修复方向（供 coder-2，非本报告实施）**
1. 在 `rag_models.py` 校验 BGE-M3 目录必须同时存在 `sparse_linear.pt` 与 `colbert_linear.pt`（FlagEmbedding 以两者同时存在为加载前提）；缺失时抛 `RagModelError`（明确原因：缺少稀疏头文件），由 `build_knowledge_retriever` 走既有显式降级：`degraded=true`、原因含 `sparse_linear.pt`、`embedding_backend=hash`、`reranker_backend=hash`，fail closed。
2. 或在部署/配置口径只接受完整目录（如 task-15 备用的 ModelScope 目录），并在启动/健康/日志校验；不得静默使用随机头。
3. 补测试：缺 `sparse_linear.pt` 的目录 → 显式 hash 降级；完整目录 → 两进程稀疏输出确定性（或用固定稀疏头加载断言）；smoke 增加 `sparse_score > 0`/query 稀疏非空/模型目录含两个 `.pt` 断言。

### 4.2 P0-RAG-02：运行期编码失败未显式降级（`probe_runtime_degrade.py`，stub 复现）

| 用例 | 实际观察 | 期望（task-15） | 判定 |
| --- | --- | --- | --- |
| A. `load_bge_providers` 抛 `RagModelError("模拟 BGE 模型加载失败")`（`milvus_uri=None`） | `build_info`: `backend=local_seed, fallback=true, degraded=true, embedding_backend=hash, reranker_backend=hash`，reason 含"BGE 模型加载失败，显式降级哈希 64 维检索（embedding_backend=hash，reranker_backend=hash，非 BGE-M3）"；`search` 同样 `degraded=true, emb=hash, rr=hash, hits=3` | 显式 degraded+原因+hash | `通过`（但产品入口不可见，见 P0-RAG-03） |
| B. 模型加载成功后文档编码运行期失败（`embed_documents` 抛 `RagModelError("模拟运行期文档编码失败（模型已成功加载）")`） | `build_knowledge_retriever(settings)` **抛 `RagModelError: 模拟运行期文档编码失败（模型已成功加载）`**（`build_ok=false`），未返回降级 info/未降级 hash | 显式 degraded+原因+backends=hash，不抛未处理异常 | `未通过` |
| C. 模型加载成功后查询编码运行期失败（`embed_documents` 成功、`embed_query` 抛 `RagModelError`） | `build_info`: `backend=local_seed, fallback=true, degraded=true`（仅"未配置 MILVUS_URI"原因）、`emb=bge-m3, rr=bge-reranker-large`；`search` **抛 `RagModelError: 模拟运行期查询编码失败（模型已成功加载）`**；`reference_hits_for_question` 返回 `[]`（`reference_entry_hits_after_query_failure=0`，`reference_entry_returns_degraded=false`） | 显式降级 hash+原因+可观察，不得静默空参考 | `未通过` |
| D. 重排运行期失败（`score` 抛 `RagModelError`，正向对照） | `search`: `degraded=true`，reason=`未配置 MILVUS_URI...；BGE 重排失败，降级为确定性公式重排: RagModelError: 模拟运行期重排失败`；`emb=bge-m3, rr=hash, hits=3`；首条 `seed:seed-s01, score=0.85, rerank_mode=formula` | 显式降级重排并暴露 backends | `通过` |

**复现步骤**：`probe_runtime_degrade.py` 通过 `SimpleNamespace` 传入 `milvus_uri=None`，monkeypatch `app.services.knowledge.load_bge_providers` 返回带 `backend/dim/embed_documents/embed_query` 的桩对象，分别构造失败点；stderr 记录 `kb-search ...` 日志。文件位于仓库临时目录 `_eval_tmp/`（结束时清理），核心断言与输出见上表。
**代码位置**：`app/services/knowledge.py:1403-1489`（`build_knowledge_retriever` 只处理加载期异常，未包裹后续运行期编码）；`knowledge.py:691-714, 716-788`（`LocalSeedVectorStore.search/_search_impl` 直接调用 `_encode_query`，无降级）；`knowledge.py:1263-1298`（`KnowledgeRetriever.search` 仅捕获 primary 异常后回退同一 embedder 的 local，未转 hash）；`knowledge.py:1787-1789`（`reference_hits_for_question` 吞所有异常返回 `[]`）。

### 4.3 P0-RAG-03：降级在信息/报告/接口不可观察

- `app/services/knowledge.py:1762-1789` `reference_hits_for_question`：
  - `:1782` `retriever, _ = build_knowledge_retriever(settings)` —— 丢弃 `VectorStoreInfo`（含 `degraded/fallback_reason/embedding_backend/reranker_backend`）；
  - `:1784` `source, _ = build_reference_source(settings, retriever=retriever)` —— 丢弃 source info；
  - `:1785-1786` 仅返回 `[item.to_dict() for item in items]`；
  - `:1787-1789` 任意异常只 `logger.warning("kb-search 参考检索失败，降级为空参考: %s", ...)` 后 `return []`。
- `knowledge.py:1499-1528` `LocalBankReferenceSource.search` 与 `ReferenceItem` 字段：`source, source_question_id, title, tags, difficulty, url, score`（实测 `reference_hits_for_question` 返回首条 keys = `["difficulty","score","source","source_question_id","source_question_url","tags","title"]`），**无 `degraded` / `degraded_reason` / `embedding_backend` / `reranker_backend`**。
- `knowledge.py:1711-1746` `build_reference_source` 返回的 `info` 仅 `local_bank/mianshiya_enabled/mianshiya_timeout_seconds/mianshiya_max_results`，不含向量检索后端/降级。
- `app/` 全量 grep（排除 `knowledge.py`/`rag_models.py`）：`embedding_backend|reranker_backend|degraded_reason` 无命中；`reference_hits_for_question` 仅 `app/engine/graph.py:77,1168` 调用并保存 `ref_hits` 列表；`/api/health` 等接口/报告无 RAG 降级字段。
- 实测（`probe_runtime_degrade.py` 用例 A）：即便加载失败已正确降级 hash（`store_info.degraded=true, emb=hash, rr=hash`），产品入口 `reference_hits_for_question` 仍返回 5 条参考、字段无任何降级标记（`reference_entry_exposes_degraded=false`）。
- 结论：目前只有直接 Python 调用 `build_knowledge_retriever`/`retriever.search` 的进程内 info（如 smoke、seed 脚本、日志 WARNING）能看到降级；考生产品链路（question-gen 参考检索 → 题集报告/API）不可观察，不符合"信息/报告/接口可观察"。

### 4.4 filters / published 实测（`probe_real_filters2.py`，ModelScope 完整目录 + 真实 Milvus，10 条 seed）

`info`: `backend=milvus, degraded=false, embedding_backend=bge-m3, reranker_backend=bge-reranker-large, indexed_count=10`；`sparse_linear_pt_exists=true`；`query_dense_dim=1024`；`query_sparse_n=14`；`mirror_sparse_nonempty=10`。

| filters | 命中 chunk_id | scores | cliff kept/candidate | 判定 |
| --- | --- | --- | --- | --- |
| `{"doc_type":"question"}` | s05, s06, s10 | 0.01778 / 0.004884 / 0.001881 | 3/10 | `通过` |
| `{"doc_type":"question","status":"published"}` | s05, s06, s10 | 同上 | 3/10 | `通过` |
| `{"doc_type":"question","status":"draft"}` | `[]` | — | 0/0 | `通过`（published 不回退） |
| `{"doc_type":"question","question_id":"seed-s05"}` | s05 | 0.01778 | 1/1 | `通过` |
| `{"doc_type":"question","job_family":"ai-agent"}` | s05, s06, s08 | 0.01778 / 0.004884 / 0.000672 | 3/7 | `通过` |
| `{"doc_type":"question","job_family":"no-such-job"}` | `[]` | — | 0/0 | `通过` |
| `{"doc_type":"question","skills":["LangGraph"]}` | s05 | 0.01778 | 1/1 | `通过`（当前小库） |
| `{"doc_type":"question","unknown_key":"x"}` | `[]` | — | 0/0 | `通过`（fail-closed） |

### 4.5 cliff 边界（`probe_cliff.py`，纯函数级，与 `app/services/retrieval.py` 一致）

| 用例 | 观察 | 判定 |
| --- | --- | --- |
| abs gap=0.5 触发 / 0.49 不触发 | 符合 | `通过` |
| rel gap 恰为 25% 触发（1.2→1.0 后 gap=0.25, hi=1.0）/ 24%（0.76）不触发 | 符合 | `通过` |
| 首对差距（10→1→0.9→0.8）不触发 cliff（仅从 min_top_k−1 开始） | 保留 4 | `通过` |
| 全 tie `[5,5,5,5,5]` | 保留 5，cutoff=5 | `通过` |
| 超过 max_top_k（12 条）截断到 10 / 断崖发生在 9 条则保 9 | 符合 | `通过` |
| 自定义 min=2,max=4 无断崖 → 按上限 4 截断；gap_negative_tie | 符合 | `通过` |

## 五、发现清单（P0 / P1 / P2）

| 编号 | 级别 | 发现 | 证据/位置 | 判定 |
| --- | --- | --- | --- | --- |
| P0-RAG-01 | P0 | HF 路径模型目录缺 `sparse_linear.pt`/`colbert_linear.pt`，FlagEmbedding 静默随机初始化稀疏头；app `embedding_backend=bge-m3, degraded=false`，sparse 通道不可复现/全零，违反"不得冒充 BGE-M3"与"稀疏向量进入 RRF" | `rag_models.py:33, 102-113, 205, 366-393`；FlagEmbedding `runner.py:77-97`、`modeling.py:128`；§4.1 实测表 | `未通过` |
| P0-RAG-02 | P0 | 加载成功后运行期编码失败不显式降级 hash：文档编码异常直接抛；查询编码异常在参考入口被吞成 `[]`，无 degraded/原因/backends=hash | `knowledge.py:1403-1489, 691-788, 1263-1298, 1787-1789`；§4.2 用例 B/C | `未通过` |
| P0-RAG-03 | P0 | 降级在产品信息/报告/接口不可观察：`reference_hits_for_question` 丢弃两份 info；参考结果 7 字段无 degraded；报告/API/health 无字段；仅服务端 WARNING 日志 | `knowledge.py:1782, 1784, 1785-1789, 1499-1528, 1711-1746`；`app/engine/graph.py:1168`；§4.3 | `未通过` |
| P1-RAG-01 | P1 | 并发检索与 `index_docs`/`index_seed_bank` 无同步：本地 store `_chunks` 写入与迭代竞态实测 `RuntimeError: dictionary changed size during iteration`；Milvus store `_mirror` 同类（:1107 写 vs :1210 迭代） | 代码 `knowledge.py:670-673` vs `:730, 742, 755, 761`；`:1107` vs `:1210`；`probe_concurrency.py`：4 readers+3 writers，`reads=344, writes=360, error_count=1, RuntimeError`，最终 `final_indexed_count=511=expected`（错误仅体现为异常/可能漏结果） | `变更请求` |
| P1-RAG-02 | P1 | 真实 smoke 门禁漏检且字段错标：`:344` 把 `old_result.embedding_backend` 写入 `search_reranker_backend`；`:435` `query_encoded_1024_dim` 只判 `query_calls>=1 and query_ms>0`，不校验 1024 维/稀疏非空；无 `sparse_score>0` 或 `sparse_linear.pt` 存在断言 → run1/run3 在 sparse 全零时仍 `passed=true` | `scripts/rag_real_smoke.py:344, 435`；smoke run1/run3 输出；§4.1 表 | `变更请求` |
| P2-RAG-01 | P2 | Milvus 过滤下推仅覆盖 `doc_type/status/question_id/job_family`；`skills` 与未知 key 未下推 Milvus，仅对本地 mirror 后过滤；Milvus 候选上限 `max(top_k*3, 20)` 在大语料下存在漏召回风险（当前 10 条库实测正确，未复现漏召回） | `knowledge.py:1161-1182`（`_build_filter_expr`）、`:1184-1260`；§4.4 | `非阻塞发现` |
| P2-RAG-02 | P2 | `tests/conftest.py:36` 用 `os.environ.setdefault`；只阻断 `.env` 读取，不覆盖外部 shell 已 export 的 `BGE_M3_MODEL_PATH/BGE_RERANKER_PATH/EMBEDDING_DEVICE`；本机当前 shell 未 export 故测试通过，外部环境污染风险存在 | `tests/conftest.py:14-36`；实测 `os.environ` 无 BGE_* 时测试通过；手动 export 后 `load_settings` 返回外部值 | `非阻塞发现` |
| P2-RAG-03 | P2 | 文档口径漂移：`docs/MODULE_DESIGN.md`（:75,142,154,160,162,221,366,463,486）与 `docs/PROJECT_PLAN.md`（:22,267,310,334,416,515）仍把「BGE-M3 dense+sparse + Milvus hybrid_search + Chroma fallback」写作目标/现状；README 已修正为诚实口径（无 Chroma / 无 hybrid_search / 写明 hash 64 降级与原因）；`check_docs` PASS 不覆盖该漂移。属 task-13 禁止改动范围，Lead-2 已计划审后更新 | 文件与行号；README 对照；`check_docs` PASS | `非阻塞发现` |
| P2-RAG-04 | P2 | 性能/启动：真实工厂构建 21.24s（HF 19.85s；模型加载约 12–14s，建索引 8.4–11.2s）；单次查询约 6–9.5s（CPU 重排 6.06–9.15s）；`reference_hits_for_question` 每次调用均走 factory/load_mirror/rerank；非阻塞但需在性能口径披露 | smoke run1 `timings_ms`（model_load 14215.68、build_and_index 11184.54、search_total 9516.97、rerank_total 9151.87）；`probe_real_filters2` 日志/耗时 | `非阻塞发现` |
| P2-RAG-05 | P2 | 微瑕：`BGE_M3Embedder` 编码缓存仅在 `len(self._encode_cache) > 4096` 时清空（可达 4097 条），且按全文缓存（长文本内存占用） | `rag_models.py:258`；§4.1 缓存计数 | `非阻塞发现` |

## 六、边界与健壮性检查记录（task-15 要求逐项）

| 检查项 | 实际观察/证据 | 判定 |
| --- | --- | --- |
| 维数/模型路径异常 | 目录不存在/无权重文件/设备非法 → `RagModelError`，`load_bge_providers` 失败 → hash 显式降级（smoke 三个负例 `no_bge_configured`/`model_path_missing`/`cuda_unavailable` 均 `hash 64` + 原因，passed）；**缺 `sparse_linear.pt` 不报错、随机初始化（P0-RAG-01）** | `未通过` |
| 空查询 | `_search_impl` `knowledge.py:727-728` 对空/空白 query 抛 `KnowledgeError("检索 query 不能为空")`；产品入口 `reference_hits_for_question` 对空 `build_reference_query` 直接 `[]` | `通过`（代码+入口行为；真实模型空 query 未跑） |
| 超长查询 / 特殊字符 | 未做真实模型独立探针（详见未验收） | `未验收` |
| filters 组合 | 见 §4.4，8 组滤波语义正确（含 published 不回退、未知 key fail-closed） | `通过` |
| 并发检索与 `index_seed_bank` | 本地 store 实测 `RuntimeError`；Milvus 同类无锁（代码审查）；见 P1-RAG-01 | `变更请求` |
| Milvus 写入后可见性等待 | `knowledge.py:1079-1116` `_wait_visible` 轮询 `chunk_id in [...]`（最多 5s，每 0.1s），返回 False 仅 warning 不抛；smoke run1 after_build 10 条可见；run2 `reused` 10 条可见 | `通过`（快速链路）；超时分支未单独触发 → `未验收` |
| 本地种子回退 | 无 Milvus 无 BGE → `local_seed, degraded=true, hash 64` 原因明确；有完整 BGE 无 Milvus → `local_seed, degraded=true, emb=bge-m3`（smoke/探针）；Milvus 初始化失败回退 local 已由单测覆盖，未单独做真实 Milvus 宕机探针 | `通过`（显式降级）；真实 Milvus 宕机 `未验收` |
| RRF/rerank/cliff 边界 | cliff 9 用例全部符合（§4.5）；rerank 真实排序与 formula 降级均实测（§4.2 D、§4.4） | `通过` |
| settings 三字段 | `.env.example:26-28` 含 `BGE_M3_MODEL_PATH`/`BGE_RERANKER_PATH`/`EMBEDDING_DEVICE`；`settings.py` 新增 3 字段并读同名 env（默认 None/None/cpu）；`config/settings.yaml` rag 配置与 `_resolve_providers` 默认 hash fallback 一致；仓库内 `.env` 未读（禁读） | `通过` |
| conftest 隔离 | `os.environ.setdefault` 仅隔离 `.env` 自动读取；外部 export 不被覆盖（P2-RAG-02） | `非阻塞发现` |
| README 口径与实现一致 | README 已明确：无 Chroma、无 `hybrid_search` 宣称；本地种子 hash 64 降级写明非等价；BGE-M3/BGE-Reranker-Large 路径说明存在；**但 README 未提示 `sparse_linear.pt` 必须存在（P0-RAG-01 相关）** | `通过`（无虚假宣称）；缺稀疏头提示 → `非阻塞发现` |
| 性能/启动耗时 | 见 P2-RAG-04 | `非阻塞发现` |
| 资源释放 | `MilvusVectorStore.close`/`BGE` 缓存对象存在（`clear_bge_provider_cache`）；真实 smoke 后集合维持 1024 维/10 条；进程退出正常；长驻服务多轮查询内存/连接释放未做压力级验证 | `通过`（脚本级）；长驻压测 `未验收` |

## 七、未验收边界（不得视为通过）

1. 真实 LLM 全链路、真实外部服务、飞书推送、M4 看板、演示视频、生产部署/压测（沿用 M3 未验收边界）。
2. **真实 CUDA/GPU** 路径：本机 CPU；`EMBEDDING_DEVICE=cuda*` 无可用设备负例已由 smoke/单测显式降级验证，但真 GPU 加载/精度/性能未验收。
3. 真实联网下载模型（含为 HF 快照补齐 `sparse_linear.pt`/`colbert_linear.pt` 的操作）：按约束未联网。
4. 超长查询（>512/8192 token）与特殊字符查询的真实 BGE-M3 行为未独立运行（只有代码路径与空查询处理证据）。
5. 大语料（>20 候选）下 Milvus 过滤召回（尤其 `skills`/未知字段 post-filter）与 ANN 召回质量未验收。
6. Milvus 宕机/重启/主从切换期间的真实检索回退、写入可见性超时分支、长驻服务并发压力与资源释放未验收。
7. MilvusVectorStore `_mirror` 并发竞态未在真实 Milvus 上复现（本地 store 已复现同类 `RuntimeError`，Milvus 为代码审查判断）。
8. 多集合同名/并发重建场景仅验证单哨兵集合保留，未覆盖并集重建竞态。
9. 外部 shell 已 export `BGE_*` 环境下的测试隔离行为仅做定向复现，未作为门禁运行全量套件。

## 八、给 coder-2 / Lead-2 的交接建议

- **放行条件（重新复评门槛）**：
  1. P0-RAG-01 修复：模型目录校验覆盖 `sparse_linear.pt`+`colbert_linear.pt`（缺失 → `RagModelError` → 显式 hash 降级并写明原因），且指定/README 的推荐模型目录含两文件；新增测试与 smoke 断言（`sparse_score>0`、query 稀疏非空、跨进程确定性或头文件存在），修复后由 evaluator-2 用完整目录与缺头目录各独立复跑一次。
  2. P0-RAG-02 修复：运行期编码失败（文档/查询）显式降级 hash 64 + 原因 + `embedding_backend/reranker_backend=hash`（或按验收口径 fail-closed 并在产品入口保留降级状态），不得抛未处理异常或静默空参考。
  3. P0-RAG-03 修复：`reference_hits_for_question` / question-gen 报告/接口至少暴露 `degraded/fallback_reason/embedding_backend/reranker_backend`（可复用 `VectorStoreInfo` 字段），使 BGE 降级在信息/报告/接口可观察；保留日志。
  4. P1-RAG-01/02 建议同批修复：store 读写加锁/快照；修正 `rag_real_smoke.py:344,435` 并补稀疏/头文件断言。
- 报告未实施任何代码修改；`_eval_tmp/` 临时脚本与输出已在复评结束时清理；哨兵集合 `eval_t15_sentinel` 已 drop；`recruit_knowledge_v1` 保持 dim 1024 / 10 条。
- 证据附件：本轮临时输出文件（`smoke_run1/2/3_legacy.json`、`runtime_degrade.json`、`concurrency.json`、`probe_embedder_sparse_modelscope{1,2}.json`、`real_filters2.json` 等）位于 `_eval_tmp/`，按约束清理，不随报告入库；关键数值已逐项写入本报告。

---

**evaluator-2 交账**：目标 = task-13 真实 RAG 候选独立复评；结果 = `未通过`（P0-RAG-01/02/03，P1-RAG-01/02，P2 5 条）；未运行/未验证项已全部标 `未验收`；本报告不构成签收结论，最终签收由 Lead-2/用户决定。
