# 真实 RAG（BGE-M3 + BGE-Reranker-Large + Milvus）签收记录 — rag-bge-signoff-001

- 签收日期：2026-12-20
- 签收身份：Lead-2（基于 `evaluator-2` 独立窄复评 `docs/reviews/rag-bge-review-002.md` 与 Lead-2 独立门禁/真实冒烟证据）
- 签收对象：`rag-bge-candidate-2`（附注标签 `rag-bge-candidate-2` → commit `c551dd3`，父 `6d18796`；代码基线；task-13 + task-16 两轮实现与返修）
- 签收标签：`rag-bge-accepted` → 本签收文档所在提交（代码与 `c551dd3` 一致；`rag-bge-candidate-2` 保持不动）
- 前置输入：`docs/reviews/rag-embedding-audit-001.md`（认账原 RAG 无 BGE-M3）、`docs/reviews/rag-bge-review-001.md`（候选-1 未通过 P0=3/P1=2）、`docs/reviews/rag-bge-decisions-001.md`（D-RAG-01..06）、`docs/reviews/rag-bge-smoke-002.md`、`docs/reviews/rag-bge-review-002.md`

## 一、结论

**内部签收通过**：真实 RAG 实现 `rag-bge-candidate-2`（`c551dd3`）P0 = 0、P1 = 0，D-RAG-01..06 全部通过；允许按计划放行 task-14（fresh-eval F-01..F-08 + CLI 跟随 `LLM_MODE=real` + `step_runs` 确定性节点 mode 口径统一）作为下一独立候选。M4（评测飞轮/飞书 Bot）继续暂缓，等待用户指令；签收不替代用户验收。

## 二、证据矩阵

| 规则来源 | 对应文件/产物/代码区域 | 验证方式 | 实际观察结果 | 结论 |
| --- | --- | --- | --- | --- |
| D-RAG-01 模型完整性，禁止随机头冒充 BGE-M3 | `app/services/rag_models.py`（`sparse_linear.pt`/`colbert_linear.pt`/权重/配置校验）；ModelScope 完整目录 vs HF 缺头快照 | Lead-2 两次独立进程真实 smoke（`data/_lead_rag_gate2/smoke1.json`/`smoke2.json`）+ 应用层探针 `probe_api_rag.py`；evaluator-2 10 个缺文件构造期探针 + smoke 7 项负例 | 缺文件构造期抛 `RagModelError` 且 loader 未调用（evaluator-2 10/10；Lead-2 应用层 HF 缺头全链路显式拒绝并降级双 hash + 缺失文件原因）；ModelScope 目录 `sparse_linear.pt` 3516B、`colbert_linear.pt` 2,100,674B；跨进程 query sparse 14 tokens、digest `9c010f6abd08ae6c`、docs 65/57/58 完全一致；smoke 负例 7/7 通过 | 通过 |
| D-RAG-02 运行期编码失败显式降级 | `app/services/knowledge.py` 文档/查询编码失败处理；`tests/test_rag_resilience.py` | evaluator-2 stub + 真实 Milvus 查询编码失败探针；Lead-2 应用层探针；smoke `runtime_doc_encode_failure`/`runtime_query_encode_failure` | 文档/查询编码失败与空返回均返回非空 hits、`degraded=true`、双 hash、原因明确；不抛未捕获异常、不静默吞空 | 通过 |
| D-RAG-03 降级可观察 | `app/engine/graph.py`、`app/services/knowledge.py`、`app/api/app.py` health、报告/题单/导出/持久化列；`tests/test_rag_status_api.py` | Lead-2 `probe_api_rag.py`（TestClient + MockProvider，临时库）；evaluator-2 独立探针 | health / decision / question-set / report / export / 持久化 3 列均带 `rag_status`；ModelScope 链路最终 `backend=milvus, built=true, degraded=false, embedding_backend=bge-m3, reranker_backend=bge-reranker-large, indexed_count=10, reference_count=3`；HF 缺头链路 `degraded=true` 双 hash + 原因；health 不重载模型 | 通过 |
| Milvus 64→1024 自动重建仅本集合 | `app/services/knowledge.py::ensure_collection`；`scripts/rag_real_smoke.py` | Lead-2 smoke run1（legacy dim64 → 重建）与 run2（复用）；evaluator-2 哨兵集合 `eval_t17_sentinel` 保留验证 | run1 `recreated` 64→1024、10 行→10 行，run2 `reused`；evaluator-2 哨兵 dim64 未被触碰；Milvus 仅 `recruit_knowledge_v1` dim1024/10 条 | 通过 |
| 真实检索命中与 BGE-Reranker-Large | 真实 smoke；Milvus `recruit_knowledge_v1` | 两次独立进程 smoke（ModelScope 完整模型 + localhost:19530） | run1/run2 各 12/12 checks 全 true；hits `seed-s05` 0.01778 / sparse 0.176402、`seed-s06` 0.004884 / 0.038078、`seed-s10` 0.001881 / 0.017492；cliff cutoff=3；耗时 model_load ≈15.1s、build ≈9.5s、search ≈7.2s（embed_query 206ms、rerank 6958ms，CPU） | 通过 |
| D-RAG-04 并发安全 | `app/services/knowledge.py` store 锁与快照 | evaluator-2 并发探针：本地 store 4 读者 + 3 写者；真实 Milvus 临时集合 | 本地 70/70 零异常；Milvus 22/22 零异常 | 通过 |
| D-RAG-05 smoke 门禁修正 | `scripts/rag_real_smoke.py` | Lead-2 两次独立进程 smoke；evaluator-2 独立复跑 | 字段错标修正；query 维度真实断言 1024；sparse 非零/跨进程一致断言；12/12 通过 | 通过 |
| D-RAG-06 P2 处置 | `tests/conftest.py`、`app/services/rag_models.py`、`README.md`、`docs/MODULE_DESIGN.md` | 代码检查 + `check_docs_consistency.py` | conftest 对 `BGE_*` 显式空值隔离；编码缓存阈值 `>=4096`；filters/性能限制已在 README 披露；`docs/MODULE_DESIGN.md` 旧 RAG 口径本次修订（见下）；`docs/PROJECT_PLAN.md` 待 Lead 决定（跟踪项） | 通过（PROJECT_PLAN 跟踪） |
| 离线回归门禁 | 全仓 | Lead-2 独立复跑（clean `c551dd3`，`data/_lead_rag_gate2/summary.log`）；evaluator-2 独立复跑 | full×2 **513 passed**（Lead-2 119.63s/123.70s；evaluator-2 128.21s/138.33s）；m0 322 / m1 86 / m2 63 / m3 11；RAG 四文件 43 passed；validate_golden --strict PASS；check_docs PASS | 通过 |
| 独立复评结论 | `docs/reviews/rag-bge-review-002.md`（89 行） | evaluator-2 独立蓝军 | 总体结论 `通过`（P0=0，P1=0）；候选-1 的 P0-RAG-01/02/03 与 P1-RAG-01/02 全部关闭；D-RAG-01..06 全通过；建议签收并放行 task-14 | 通过 |

## 三、文档修订与口径

- `docs/MODULE_DESIGN.md`：§1 存储行、§3.1 Milvus、§3.2 入库、§3.3 检索/回退/验收信号、§5.2 参考检索、§7 里程碑及待拍板项已改为当前真实实现口径（Milvus 仅存稠密 1024 + 元数据，稀疏权重进程内镜像参与 RRF，无 `hybrid_search`；无 Chroma 回退，改为显式本地种子/哈希 64 维降级 + `degraded` 可观察；真实 BGE 需完整模型目录含 `sparse_linear.pt`/`colbert_linear.pt`；64→1024 仅重建本集合）。
- `README.md`：已在 task-13/task-16 更新为真实 BGE-M3/Reranker 口径并披露 filters、性能与降级边界；`scripts/check_docs_consistency.py` PASS。
- `docs/PROJECT_PLAN.md`：仍存旧 RAG 口径（如 `hybrid`/`Chroma`/BGE 表述），按 Lead 指示留待 Lead 决定修订，列为非阻塞跟踪项。

## 四、遗留项（非阻塞）

- P2/OBS-1：真实 Milvus 查询编码失败时 `result.backend` 仍为 `milvus` / `fallback=false`，但 `degraded=true`、双 hash、原因明确——语义后续统一。
- OBS-2：`app/engine/graph.py:1170` question_gen 调用检索未显式传 settings/retriever，回退 `load_settings()`（M1 既有模式；与 `create_app(load_settings())` 生产路径同源）。
- OBS-3：出题前报告 `rag_status` 为 fail-closed 默认“尚未构建/hash”，出题/决策后刷新真实值。
- OBS-4：filters 中 `skills`/未知键仅本地后过滤、Milvus 候选上限 `max(top_k*3,20)` 的大语料召回风险已在 README 披露；CPU 构建约 20s、单查约 6–9.5s。
- 小项：`.env.example` 第 26–28 行已有 `BGE_M3_MODEL_PATH`/`BGE_RERANKER_PATH`/`EMBEDDING_DEVICE=cpu`，缺注释说明（不绕过 Safety Net 修改，记为已知小项）。
- 历史标注：`docs/reviews/rag-bge-smoke-001.md` 的 HF 缺头路径 9/9 已由该文档「6. 更正」作废，不得作为 BGE-M3 稀疏能力证据。

## 五、未验收边界

真实 LLM 输出质量/成本/时延、真实飞书 Bot 与事件订阅、真 GPU（本机 torch 为 CPU 版）、联网补装模型、超长/特殊字符、大语料召回、Milvus 宕机与多 worker、长驻进程资源释放、压测/生产部署、真实用户验收。

## 六、签收决定与后续

1. 签收 `rag-bge-candidate-2`（`c551dd3`）；本提交打附注标签 `rag-bge-accepted`。
2. 允许放行 task-14（批次 B）：基线 `rag-bge-candidate-2`/本签收提交；内容为 `docs/reviews/fresh-eval-fix-plan-001.md` 覆盖的 F-01..F-08（F-01..F-04 阻塞用户 M3 验收，F-05..F-08 同批）+ CLI 跟随 `LLM_MODE=real`（或明确标注 CLI 固定 Mock + `--real`）+ `step_runs` 确定性节点 mode 口径统一；独立新提交，不混 docs/reviews；完成后 Lead-2 独立门禁 + 并发探针 → 打 `m3-fix-candidate-1` → evaluator-2 独立复评 `m3-fix-review-001.md` → 通过后交用户 M3 验收。
3. M4 不启动；不 push GitHub；不读/改 `.env`；旧标签不动。
4. 用户须自行将 `.env` 的 `BGE_M3_MODEL_PATH` 指向完整 ModelScope 目录 `D:/ai_models/modelscope_cache/models/BAAI--bge-m3/snapshots/master`（含 `sparse_linear.pt`/`colbert_linear.pt`；HF 缓存快照缺这两文件，不得使用）；`BGE_RERANKER_PATH` 指向 `D:\ai_models\modelscope_cache\models\BAAI--bge-reranker-large\snapshots\master`，`EMBEDDING_DEVICE=cpu`。
