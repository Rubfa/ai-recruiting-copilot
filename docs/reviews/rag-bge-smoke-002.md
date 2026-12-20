# RAG BGE 候选-2 独立门禁与真实 ModelScope 冒烟取证（Lead-2）

- 日期：2026-12-20
- 候选基线：`c551dd3`（父 `6d18796`）
- 候选标签：`rag-bge-candidate-2` → `c551dd3`（附注标签；`rag-bge-candidate-1`→`4b0cf61` 未移动）
- 结论口径：本文件是 **Lead-2 的独立门禁与真实冒烟取证记录**，不是签收结论；候选-2 是否通过由 evaluator-2 按 `docs/reviews/rag-bge-decisions-001.md`（D-RAG-01..06）与 `docs/reviews/rag-bge-review-001.md` 复评后给出。
- 边界：未读取/未修改 `.env`（本文件不含任何密钥值）；未 push；未改动源码/测试；仅新增本报告并提交；`.env.example` 未触碰（安全策略拦截，已知小项）。
- 模型事实（本机离线缓存，零下载）：
  - BGE-M3 完整 ModelScope 目录：`D:/ai_models/modelscope_cache/models/BAAI--bge-m3/snapshots/master`（`pytorch_model.bin` 2,271,145,830B；`sparse_linear.pt` 3,516B；`colbert_linear.pt` 2,100,674B；`config.json` 687B）。
  - BGE-Reranker-Large：`D:/ai_models/modelscope_cache/models/BAAI--bge-reranker-large/snapshots/master`（`model.safetensors` 2,239,618,772B；`onnx/model.onnx` 仅 618KB，不使用）。
  - HF 快照 `C:\Users\23326\.cache\huggingface\hub\models--BAAI--bge-m3\snapshots\5617a9f61b028005a4858fdac845db406aefb181` 缺 `sparse_linear.pt`/`colbert_linear.pt`，按 D-RAG-01 不得用于真实 BGE-M3 路径（本次实证被显式拒绝并降级 hash，见 §4）。
  - 用户 `.env` 应使用上面 ModelScope BGE-M3 完整目录（此前给出的 HF 路径更正为 ModelScope 路径）。

## 1. 独立离线门禁（`c551dd3`，干净工作树）

执行环境：`.venv/Scripts/python.exe`（Python 3.12.11，torch 2.16.0+cpu / transformers 5.27.1 / FlagEmbedding 1.4.2 / pymilvus 3.0.5）；临时目录指向仓库内 `data/_lead_rag_gate2/tmp`（TEMP/TMP/TMPDIR，避免本环境 `%TEMP%` 不可用问题）；工作树前后均为 clean。

| 门禁 | 实际观察 | 结论 |
| --- | --- | --- |
| `compileall -q app scripts tests` | rc=0 | 通过 |
| 全量 pytest 第 1 次（`-o addopts="" -q`） | **513 passed, 1 warning in 119.63s**（0 failed/skipped） | 通过 |
| 全量 pytest 第 2 次 | **513 passed, 1 warning in 123.70s** | 通过 |
| `-m m0_contract` | **322 passed**, 191 deselected, 47.83s | 通过 |
| `-m m1_contract` | **86 passed**, 427 deselected, 16.66s | 通过 |
| `-m m2_contract` | **63 passed**, 450 deselected, 53.86s | 通过 |
| `-m m3_contract` | **11 passed**, 502 deselected, 7.12s | 通过 |
| RAG 四文件（`test_rag_bge.py`、`test_m1_rag.py`、`test_rag_resilience.py`、`test_rag_status_api.py`） | **43 passed in 3.01s** | 通过 |
| `scripts/validate_golden.py --strict` | GOLDEN VALIDATION PASSED：3 JD / 36 resumes / categories 11/11 / injections=2 / pii_hits=0 / errors=0 | 通过 |
| `scripts/check_docs_consistency.py` | PASS：6 份文档口径一致（禁止残留 0；README 本地链接全部存在） | 通过 |

## 2. 真实 ModelScope BGE-M3 + BGE-Reranker-Large + Milvus 冒烟（两次独立进程）

命令（两次分别输出到 `data/_lead_rag_gate2/smoke1.json`、`smoke2.json`，不覆盖入库证据文件）：

```text
.venv/Scripts/python.exe scripts/rag_real_smoke.py \
  --m3-path "D:/ai_models/modelscope_cache/models/BAAI--bge-m3/snapshots/master" \
  --reranker-path "D:/ai_models/modelscope_cache/models/BAAI--bge-reranker-large/snapshots/master" \
  --milvus-uri http://localhost:19530 --collection recruit_knowledge_v1 \
  --seed-legacy-hash-first --json-out <独立 JSON 路径>
```

- 运行耗时：第 1 次 76s（rc=0）；第 2 次 72s（rc=0）；两次 `passed=true`。
- 12 项 checks 两次全 true：`negative_cases_explicit_degraded`、`real_models_loaded`、`model_files_complete_with_sparse_colbert`、`milvus_backend_real`、`collection_dim_1024`、`seed_indexed`、`search_real_bge_not_degraded`、`hits_reranked_by_real_bge`、`query_encoded_1024_dim`、`sparse_weights_non_zero`、`sparse_cross_process_deterministic`、`legacy_64_to_1024_rebuilt`。
- 集合重建：`before={dim:64,row_count:10}` → `after_build={dim:1024,row_count:10}` → `after_search={dim:1024,row_count:10}`，`collection_action=recreated`（仅本应用集合）。
- 真实后端事实：`store_info={backend:milvus, degraded:false, embedding_backend:bge-m3, reranker_backend:bge-reranker-large, indexed_count:10, collection:recruit_knowledge_v1}`；`search.backend=milvus`、`degraded=false`。
- 模型加载与耗时（第 1 次）：`model_load=15056.65ms`；`build_and_index=9532.5ms`；`search_total=7220.55ms`（`rerank_total=6958.42ms`、`embed_query_total=206.05ms`）。
- 检索命中（两次一致）：`seed:seed-s05` score 0.017780 / sparse 0.176402；`seed:seed-s06` 0.004884 / 0.038078；`seed:seed-s10` 0.001881 / 0.017492；cliff 在第 3 名与第 4 名 gap=0.0012（rel=64.3%）截断保留 3 条。
- 稀疏事实（两次各自主进程与两次独立子进程完全一致，run1 与 run2 `main_process` 相等）：query `dense_dim=1024, sparse_tokens=14, sparse_weight_sum=2.577166, sparse_digest=9c010f6abd08ae6c`；前 3 条文档 `sparse_tokens=65/57/58`，`sparse_weight_sum=7.038707/6.529446/6.620463`。
- 7 项负例全部 `check_passed=true` 且显式降级并给出可读原因：
  - `no_bge_configured`、`model_path_missing`、`cuda_unavailable`；
  - `missing_sparse_linear_pt`、`missing_colbert_linear_pt`（`RagModelError` 列出缺失文件，降级 hash 64，不加载权重、不冒充 bge-m3）；
  - `runtime_doc_encode_failure`（文档编码失败 → 跳过 Milvus 回退本地种子 hash 64，`embedding_backend=hash`、`reranker_backend=hash`，hits≥1，原因含“BGE 文档编码失败”）；
  - `runtime_query_encode_failure`（查询编码失败 → 显式 hash 检索，非空结果且双 backend=hash）。

## 3. 应用层真实 BGE 路径与降级可观察性独立探针

探针脚本：`data/_lead_rag_gate2/probe_api_rag.py`（仅写 `data/_lead_rag_gate2/` 下临时 SQLite/对象目录，不改源码/测试/`.env`；通过进程环境变量 `BGE_M3_MODEL_PATH`/`BGE_RERANKER_PATH`/`EMBEDDING_DEVICE`/`MILVUS_URI` 指向完整 ModelScope 目录与本地 Milvus，`create_app` + Mock LLM 跑通岗位→上传→筛选→通过→题单全链路）。

真实路径（35.1s，rc=0）：
- `/api/health` 在首次出题检索前：`{built:false, degraded:true, embedding_backend:hash, reranker_backend:hash, degraded_reason:"知识库检索器尚未构建，按显式降级口径展示…"}`（不冒充真实模型）。
- `POST /api/decisions` 通过（HTTP 200）后：`rag_status={backend:milvus, built:true, degraded:false, embedding_backend:bge-m3, reranker_backend:bge-reranker-large, collection:recruit_knowledge_v1, indexed_count:10, reference_count:3}`；
- 题单响应与持久化题单（`GET /api/question-sets/{app}`）携带同一 `rag_status`；`/api/health` 最终 `rag` 段同值（`built:true`）；题单 Markdown 导出含 `rag_status:` 行；`GET /api/screenings/{app}/report` HTTP 200；题单 1 份；集合由 64 维自动重建为 1024 维 10 条。
- 探针首跑的意外实证（D-RAG-01）：当图节点经环境/`.env` 读到 HF 不完整快照时，模型加载被 `RagModelError: BGE-M3 模型目录缺少必需文件: sparse_linear.pt, colbert_linear.pt` 显式拒绝，`health`、报告/题单 `rag_status` 与 Markdown 导出均显示 `degraded=true`、双 `hash` 与缺失文件原因；未出现“sparse 全 0 仍报 bge-m3”的冒名（该次运行导致 Milvus 集合被 hash 路径重建为 64 维，随后真实路径探针已重建回 1024 维 10 条，最终 Milvus 状态为 1024 维 10 条）。

## 4. 观察项（非阻塞，供 evaluator-2 复评核对）

1. **图节点参考检索的配置来源（历史模式，非候选-2 引入）**：`app/engine/graph.py:1170` 的 `question_gen` 调用 `reference_search_for_question(...)` 时未传 `settings`/`retriever`，`app/services/knowledge.py:2076-2084` 回退 `load_settings()`（进程环境/.env）。生产 `create_app(load_settings())` 下与注入 settings 同源；仅当调用方注入与进程环境不同的 settings（如测试/探针）时参考检索会按环境变量解析（`tests` 因 `conftest.py` 显式空值隔离而未暴露）。本项不影响 D-RAG-01..06 的候选-2 验收，属既有设计口径。
2. **报告早于出题检索的 `rag_status`**：筛选报告在出题节点之前生成，`GET /api/screenings/{app}/report` 在题单未生成时展示“尚未构建/显式降级默认值”；题单与决策完成后 `health`/题单/决策响应展示真实 `bge-m3` 状态。报告视图在题单完成后是否回填真实状态（`app/api/app.py:1028-1043` 仅当缺字段时回填），建议 evaluator-2 判定是否符合 D-RAG-03 口径。

## 5. 未验收边界

- 未做：真实 LLM 全链路质量、真实外部服务压测、多 worker/生产部署、GPU 运行、超长/特殊字符与大语料召回、Milvus 宕机真实并发、长驻进程资源释放。
- 本报告所有数据均为 Lead-2 本轮在 `c551dd3` 上的独立复跑结果；未采信 coder-2 自测数字作为结论依据（自测与独立结果一致）。
