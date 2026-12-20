# task-15 复评裁决与候选-2 返修口径（D-RAG-01..06）

- 裁决人：Lead-2（经 lead 裁决确认：返修 P0 三项 + P1 两项，不得签收候选-1）
- 日期：2026-12-20
- 依据：`docs/reviews/rag-bge-review-001.md`（evaluator-2，结论未通过：P0=3 / P1=2 / P2=5）
- 被评候选：`rag-bge-candidate-1` → `4b0cf61`（**不签收、不移动标签**）
- 当前基线：`1be032b`（已归档复评报告；`git status` 仅本裁决与更正的提交）

## 1. 裁决总则

1. 采信 evaluator-2 复评结论；`rag-bge-candidate-1` 未通过，不签收、不放行 task-14、不更新 MODULE_DESIGN/PROJECT_PLAN RAG 口径。
2. coder-2 在最新 HEAD（本裁决提交之后）**另起 commit** 修复 P0-RAG-01/02/03 与 P1-RAG-01/02；**不得 amend、不得移动 `rag-bge-candidate-1`**；task-14 继续冻结。
3. 返修完成 → Lead-2 独立复跑（离线门禁 + 真实 ModelScope 完整目录 smoke + 跨进程稀疏一致性 + 缺头/运行期负例 + 报告/API/health 可观察 + Milvus 1024 维复核）→ 工作树 clean → 打附注标签 `rag-bge-candidate-2` → 派 evaluator-2 复评（`docs/reviews/rag-bge-review-002.md`）；通过后再更新 `docs/MODULE_DESIGN.md` 并签收。

## 2. 返修口径

### D-RAG-01（P0-RAG-01 模型完整性，禁止冒用 BGE-M3 稀疏）

- 加载 BGE-M3 前必须校验目录内**必需文件**同时存在：`sparse_linear.pt`、`colbert_linear.pt`、主权重（`pytorch_model.bin` 或 `model.safetensors`）、`config.json` 与 tokenizer 必需文件（`tokenizer.json`/`sentencepiece.bpe.model` 等按实际加载所需校验）。缺任一即抛 `RagModelError`（原因明确列出缺失文件名），由 `build_knowledge_retriever` 走既有**显式降级**：`degraded=true`、原因含 `sparse_linear.pt`/缺失文件名、`embedding_backend=hash`、`reranker_backend=hash`。
- **禁止** FlagEmbedding 静默随机初始化稀疏头后仍报 `embedding_backend=bge-m3`/`degraded=false`。任何稀疏通道不可用的情形不得以 `bge-m3` 名义出结果。
- `describe_model_files` 输出补充 `sparse_linear_pt_exists`、`colbert_linear_pt_exists` 及字节数；重排器目录必须继续校验真实权重（不得用 618KB 的 `onnx/model.onnx`）。
- 推荐模型目录口径（README、报告、用户说明统一）：`BGE_M3_MODEL_PATH=D:/ai_models/modelscope_cache/models/BAAI--bge-m3/snapshots/master`（含两个 `.pt`）；**HF 缓存快照缺两文件，不得推荐、不得作为默认值**；`BGE_RERANKER_PATH=D:/ai_models/modelscope_cache/models/BAAI--bge-reranker-large/snapshots/master`、`EMBEDDING_DEVICE=cpu`。
- 测试与 smoke：① 缺 `sparse_linear.pt` 目录 → 显式 hash 降级（负例通过）；缺 `colbert_linear.pt` 同理；② 完整目录 → 稀疏非空且跨进程确定（两次独立进程 doc 稀疏计数与 query sparse token 权重完全一致）；③ smoke 增加断言：模型目录两 `.pt` 存在、query 稀疏 token 数 > 0、hits 的 `sparse_score` 非全零、跨进程一致性（或等价确定性证据）、缺头负例；**sparse 全零/随机时 `passed` 必须为 false**。

### D-RAG-02（P0-RAG-02 运行期编码失败显式降级）

- 模型加载成功后发生运行期编码失败必须被捕获并显式降级：
  - 文档编码（build/索引阶段）失败 → 不抛未处理异常；返回本地种子 hash 64 降级：`degraded=true`、原因写明“BGE 文档编码失败，降级哈希 64 维”、`embedding_backend=hash`、`reranker_backend=hash`。
  - 查询编码失败（search 阶段）→ 显式降级 hash 64：返回 hash 检索结果（非空，最多 top_k）、`degraded=true`、原因写明“BGE 查询编码失败，降级哈希 64 维”、双 backend=hash；`reference_hits_for_question` 不得吞为 `[]` 后继续报正常，必须在返回结构中携带降级状态（见 D-RAG-03）。
  - 重排运行期失败维持现有 formula 重排显式降级与 `reranker_backend=hash`。
  - 运行成功时不得误报降级。
- 测试：stub `load_bge_providers` 分别制造文档编码失败、查询编码失败（含空返回）负例，断言 degraded/reason/backends/hits 行为；重排失败正向对照保持通过。

### D-RAG-03（P0-RAG-03 降级在产品链路可观察）

- `reference_hits_for_question` 不得丢弃 `build_knowledge_retriever` 与 `build_reference_source` 的 info/降级状态；产品链路必须可观察 `degraded`、`degraded_reason`/`fallback_reason`、`embedding_backend`、`reranker_backend`（可复用 `VectorStoreInfo` 字段）。
- 透传落点（至少全部满足）：
  1. 题集生成参考检索结果/报告（`MatchReport`/`QuestionSet` 或 `flags` 字段承载，并写入持久化 payload；`graph.py` 处不得丢弃）；
  2. API 响应：题集/报告/健康检查等能读取到降级字段（additive 字段，保持既有响应兼容）；
  3. `/api/health` 增加知识库/RAG 状态段（backend、degraded、degraded_reason、embedding_backend、reranker_backend、collection、indexed_count）——**不得让 `/api/health` 每次请求重新加载重模型**（使用缓存/轻量状态，测试时限约束下完成）。
- 降级时产品入口必须出现可观察标记（不是仅日志 WARNING）；正常 BGE 模式下 `degraded=false` 且 backend=bge-m3/bge-reranker-large。
- 补契约测试：模拟模型加载失败降级时，reference 返回、题集 payload、API 报告、`/api/health` 均含 degraded 标记与原因/backends=hash；正常模式对应字段为 bge-m3/bge-reranker-large、degraded=false。

### D-RAG-04（P1-RAG-01 并发安全）

- `LocalSeedVectorStore` 的 `_chunks/_dense/_sparse` 与 `MilvusVectorStore` 的 `_mirror/_mirror_dense/_mirror_sparse`：写入（index_docs/index_seed_bank/load_mirror）与读取（search/迭代）加 `threading.RLock`，迭代前取快照副本；避免 `RuntimeError: dictionary changed size during iteration` 与漏读。
- 补并发回归测试：≥4 读者 + 3 写者并发执行，无异常、最终 indexed_count 一致、查询结果有效。

### D-RAG-05（P1-RAG-02 smoke 门禁修正）

- `scripts/rag_real_smoke.py:344`：`search_reranker_backend` 改为取 `old_result.reranker_backend`。
- `:435` `query_encoded_1024_dim`：真正校验查询编码维度=1024（如取得 query dense 向量长度/编码输出维度并断言），不得只判 `query_calls>=1 and query_ms>0`。
- 增加稀疏断言：query 稀疏 token 数 > 0、hits sparse_score 非全零、跨进程一致性；缺头目录负例显式 hash 降级；smoke 的 `passed` 判定必须覆盖这些检查。

### D-RAG-06（P2 处置）

- `tests/conftest.py`：对 `BGE_M3_MODEL_PATH`、`BGE_RERANKER_PATH`、`EMBEDDING_DEVICE` 使用与其它隔离项一致的**显式空值**（阻断外部 shell export 污染；定向测试可 monkeypatch 覆盖）。
- filters `skills`/未知键未下推 Milvus 与大语料候选上限：本轮不改实现，README 披露为已知限制（当前 10 条种子库实测正确）；不阻塞候选-2。
- 编码缓存上限微瑕：可顺手改为 `>=4096` 清理，不阻塞。
- `docs/MODULE_DESIGN.md`、`docs/PROJECT_PLAN.md` 口径漂移：由 Lead-2 在候选-2 复评通过后统一修订；本轮 coder-2 **不改**这两份文档。
- 性能口径：README 如实披露 CPU 真实模式构建约 20s、单次查询约 6–9.5s（重排占主要耗时）的已知性能观察。

## 3. 候选-2 交付门禁（coder-2 自报 + Lead-2 独立复跑）

- 离线：全量 pytest（≥500 通过、0 skipped/xfail 新增）、m0 322 / m1 86 / m2 63 / m3_contract 11、rag 测试（新增负例/并发/可观察测试）、golden --strict、check_docs；
- 真实：ModelScope 完整 BGE-M3 目录 + 完整 reranker + 真实 Milvus（`recruit_knowledge_v1` 保持 1024 维/10 条），smoke 两次独立进程跨进程稀疏一致、缺 `sparse_linear.pt`/缺 `colbert_linear.pt` 负例显式降级、运行期文档/查询编码失败显式降级、降级在产品入口可观察；
- 工作树 clean、无临时物残留、不 push、不移动 `rag-bge-candidate-1`；Lead-2 独立复跑后打 `rag-bge-candidate-2`。
