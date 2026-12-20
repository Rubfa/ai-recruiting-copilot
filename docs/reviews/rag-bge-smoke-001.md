# task-13 真实 RAG（BGE-M3 + BGE-Reranker-Large + Milvus）独立门禁证据

- 评审对象：commit `4b0cf61`（`feat(rag): 接入真实 BGE-M3 与 BGE-Reranker-Large，Milvus 64→1024 维重建并显式保留哈希降级`）
- 候选标签：`rag-bge-candidate-1`（附注标签，指向 `4b0cf61`）
- 复跑人：Lead-2（独立复跑，不复用 coder-2 自测结果）
- 时间：2026-12-20 10:23–10:31（Asia/Shanghai）
- 环境：Windows 11，`.venv` Python 3.12.11，工作树 clean；Milvus `http://localhost:19530`，集合 `recruit_knowledge_v1`
- 状态：**候选门禁证据，待 evaluator-2 全面独立复评；本报告不构成最终验收**

## 1. 离线门禁（工作树 `4b0cf61`，clean）

| 验收项 | 命令 | 实际观察 | 结论 |
| --- | --- | --- | --- |
| 全量测试 | `pytest -q -o addopts=""` | `500 passed, 1 warning in 117.16s` | 通过 |
| RAG 单测 | `pytest tests/test_rag_bge.py tests/test_m1_rag.py` | `30 passed in 0.95s` | 通过 |
| M0 契约 | `pytest -m m0_contract` | `322 passed, 178 deselected in 46.84s` | 通过 |
| M1 契约 | `pytest -m m1_contract` | `86 passed, 414 deselected in 17.46s` | 通过 |
| M2 契约 | `pytest -m m2_contract` | `63 passed, 437 deselected in 50.18s` | 通过 |
| M3 契约 | `pytest -m m3_contract` | `11 passed, 489 deselected in 7.06s` | 通过 |
| Golden 严格校验 | `python scripts/validate_golden.py --strict` | `GOLDEN VALIDATION PASSED (strict=True): 3 JD / 36 resumes / categories 11/11 / injections=2 / pii_hits=0 / errors=0` | 通过 |
| 文档口径一致性 | `python scripts/check_docs_consistency.py` | `PASS: 6 份文档口径一致（禁止残留 0；冻结口径齐全；README 本地链接全部存在）` | 通过 |

> 临时目录说明：本机 DSH 会话下 `.venv` Python 无法写入 `%TEMP%`（只读/权限拒绝），门禁通过设置 `TMPDIR/TMP/TEMP` 指向仓库内 `_gate_tmp` 完成；`_gate_tmp` 已在提交前清理。

## 2. 真实 BGE-M3 + BGE-Reranker-Large + Milvus 冒烟（本机真实模型与真实 Milvus）

命令（显式传参，不依赖仓库 `.env`；`--seed-legacy-hash-first` 先建旧 64 维集合，验证自动重建）：

```bash
.venv/Scripts/python.exe scripts/rag_real_smoke.py \
  --m3-path "C:/Users/23326/.cache/huggingface/hub/models--BAAI--bge-m3/snapshots/5617a9f61b028005a4858fdac845db406aefb181" \
  --reranker-path "D:/ai_models/modelscope_cache/models/BAAI--bge-reranker-large/snapshots/master" \
  --device cpu --milvus-uri http://localhost:19530 --collection recruit_knowledge_v1 \
  --seed-legacy-hash-first --json-out "_gate_tmp/task13-rag-real-smoke-lead2.json"
```

| 证据项 | 实际观察 | 结论 |
| --- | --- | --- |
| 脚本退出码 / 总判定 | `EXIT=0`；`passed=true`，`checks` 9/9 全为 `true` | 通过 |
| 真实模型文件 | BGE-M3：`pytorch_model.bin` 2,271,145,830 字节；重排器：`model.safetensors` 2,239,618,772 字节；`embedding_backend=bge-m3`、`reranker_backend=bge-reranker-large` | 通过 |
| Milvus 自动重建本集合 64→1024 | 建索引前 `dim=64,row_count=10`；重建后 `dim=1024,row_count=10`，`collection_action=recreated`；`store_dim=1024` | 通过 |
| 真实检索未降级 | `backend=milvus`、`degraded=false`、`degraded_reason=""`、`embedding_backend=bge-m3`、`reranker_backend=bge-reranker-large` | 通过 |
| 命中与真实重排分 | 命中 3 条：`seed:seed-s05`（score/rerank 0.01778）、`seed:seed-s06`（0.004884）、`seed:seed-s10`（0.001881）；`cliff.kept=3`（rrf_k=60，dense/sparse 各 0.5） | 通过 |
| 查询向量维度 | `query_encoded_1024_dim=true` | 通过 |
| 负例（未配置） | `no_bge_configured`：显式降级 `embedding_backend=hash`、`reranker_backend=hash`，原因含“未配置 BGE_M3_MODEL_PATH / BGE_RERANKER_PATH，显式降级哈希 64 维检索…非 BGE-M3” | 通过 |
| 负例（模型路径不存在） | `model_path_missing`：显式降级 hash 64 维，原因含“BGE-M3 模型路径不存在” | 通过 |
| 负例（CUDA 不可用） | `cuda_unavailable`（`EMBEDDING_DEVICE=cuda`，当前 torch CPU 版）：显式降级 hash 64 维，原因含“当前 PyTorch 无可用 CUDA 设备” | 通过 |
| 耗时（CPU，16 线程） | 模型加载 12,072.82ms；建索引/嵌入文档 8,639.42ms（embed_documents 7,110.46ms）；单次查询检索 6,316.11ms（embed_query 202.49ms + 重排 6,063.61ms） | 已记录 |

## 3. 应用真实配置路径验证（环境变量方式模拟 `.env` 三行，不修改 `.env`）

在本机进程环境显式设置 `BGE_M3_MODEL_PATH`（HF 缓存 BGE-M3 目录）、`BGE_RERANKER_PATH`（`bge-reranker-large` 目录）、`EMBEDDING_DEVICE=cpu`，由 `load_settings()` 读取其余配置（`LLM_MODE` 等来自用户 `.env`）：

| 观察项 | 实际观察 | 结论 |
| --- | --- | --- |
| `load_settings()` | `llm_mode=LLMMode.REAL`，`milvus_uri=http://localhost:19530`，`milvus_collection=recruit_knowledge_v1`，三项目录/设备字段均已读入（`bge_m3_path_set=True`、`reranker_path_set=True`、`device=cpu`） | 通过 |
| `build_knowledge_retriever(settings)` | `backend=milvus`、`fallback=false`、`degraded=false`、`embedding_backend=bge-m3`、`reranker_backend=bge-reranker-large`、`indexed_count=10` | 通过 |
| `retriever.search("LangGraph 多步 Agent 工作流如何编排与恢复？", top_k=3)` | `backend=milvus`、`degraded=False`、`embedding_backend=bge-m3`、`reranker_backend=bge-reranker-large`；构建耗时约 19.85s、检索耗时约 6.12s（CPU） | 通过 |

## 4. 观察与未验收边界

1. **启动耗时（P2 观察）**：CPU 下每次 `build_knowledge_retriever` 都会重新加载两个模型并重新编码 10 条种子文档（约 20s 构建），运行期检索单次约 6s（重排占约 6s）。后续可作为性能优化项（缓存/复用），不影响本轮功能验收。
2. **`.env.example` 注释**：仅有三行键值占位（`BGE_M3_MODEL_PATH=`、`BGE_RERANKER_PATH=`、`EMBEDDING_DEVICE=cpu`），缺少用途注释；按 lead 指示不绕过 Safety Net 修改，记为已知小项。
3. **`docs/MODULE_DESIGN.md` RAG 口径**：仍含 BGE-M3/BGE-Reranker-Large 目标设计表述；将在 evaluator-2 复评通过、签收本轮时由 Lead-2 统一更新，避免在复评前改动基线之外文档。
4. **未验收**：GPU/CUDA 路径（本机 torch 为 CPU 版）；真实 LLM 在 RAG 真实模式下的生成质量（生成质量不作本轮 RAG 验收主张）；前端/飞书/M4。
5. **`.env` 未被 Lead-2 修改**：真实运行需用户在 `.env` 中自行写入三行（模型目录可用 `C:/Users/23326/.cache/huggingface/hub/models--BAAI--bge-m3/snapshots/5617a9f61b028005a4858fdac845db406aefb181` 或 `D:/ai_models/modelscope_cache/models/BAAI--bge-m3/snapshots/master`，重排器 `D:/ai_models/modelscope_cache/models/BAAI--bge-reranker-large/snapshots/master`，设备 `cpu`）。

## 5. 门禁结论

| 项目 | 结论 |
| --- | --- |
| 离线全部门禁（全量 500 / 契约 322+86+63+11 / golden / check_docs） | 通过（Lead-2 本轮独立复跑） |
| 真实 BGE-M3 + BGE-Reranker-Large + Milvus 检索与 64→1024 重建 | 通过（Lead-2 本轮独立复跑） |
| 显式降级边界（未配置 / 路径不存在 / CUDA 不可用） | 通过（均为 hash 64 维显式 degraded） |
| 最终验收 | **未验收**——待 evaluator-2 对 `rag-bge-candidate-1`（`4b0cf61`）全面独立复评后由 Lead 主持签收 |

## 6. 更正（2026-12-20 10:50，以 evaluator-2 复评 `rag-bge-review-001.md` 为准）

- 本报告第 2 节的真实冒烟使用了 **HF 缓存快照目录**。evaluator-2 复核证实该目录**缺少 `sparse_linear.pt` 与 `colbert_linear.pt`**，FlagEmbedding 加载时会对缺失的稀疏头随机初始化，导致稀疏通道跨进程不一致或全零（本报告第 2 节的 9/9 未覆盖稀疏分非零/确定性断言）；第 3 节应用配置路径同样使用的是该不完整目录。
- 因此本报告第 2、3 节**不能**作为“真实 BGE-M3 稀疏能力通过”的证据，仅能证明稠密向量 + 重排 + Milvus 64→1024 重建与显式降级链路可运行。**真实完整模型目录为 `D:/ai_models/modelscope_cache/models/BAAI--bge-m3/snapshots/master`**（含 `sparse_linear.pt` 3516B、`colbert_linear.pt` 2,100,674B）。
- 复评结论：`rag-bge-candidate-1`（`4b0cf61`）**未通过**（P0-RAG-01/02/03，P1-RAG-01/02）；详见 `docs/reviews/rag-bge-review-001.md` 与裁决 `docs/reviews/rag-bge-decisions-001.md`。
- **Lead-2 自我批判**：门禁未校验稀疏头文件与稀疏分非零/确定性，误把不完整 HF 目录写入用户 `.env` 指引；已在用户说明与裁决中更正。用户 `.env` 的 `BGE_M3_MODEL_PATH` 请改用上述 ModelScope 完整目录。
