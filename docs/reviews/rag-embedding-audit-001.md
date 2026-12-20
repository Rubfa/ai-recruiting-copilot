# RAG 嵌入/重排能力审计（rag-embedding-audit-001）

- 日期：2026-12-20
- 触发：用户 m02127 质问“当前 BGE-M3 都没有配置，你的 RAG 是怎么进行验收的”
- 审计人：Lead-2（独立核查当前仓库代码与文档）
- 基线：HEAD `260ed2e`（M3 签收基线 `m3-accepted → 3ec46ef`；M3 代码候选 `m3-candidate-2 → 56201d2`）
- 结论词口径：`通过 / 未通过 / 变更请求 / 非阻塞发现 / 未验收`

## 1. 结论摘要

1. **当前 RAG 没有 BGE-M3，也没有 BGE-Reranker-Large。** 现有实现是确定性哈希嵌入（MD5 投影，64 维，L2 归一化）+ 词频稀疏 + 加权 RRF + 公式伪重排（`0.85 * 归一化稠密分 + 0.15 * 词法重叠`）+ 断崖截断；Milvus 集合 `recruit_knowledge_v1` 的向量字段维度为 64。
2. **README 与 MODULE_DESIGN 把目标设计写成了既成事实。** 多处写“BGE-M3 稠密 1024 + 稀疏 `lexical_weights` 双索引、hybrid_search、BGE-Reranker-Large、断崖 TopK、不可用时回退 Chroma”，与实现不符；签收记录（m1/m2/m3 review 与 signoff）的“未验收”清单也未覆盖“语义检索质量/BGE-M3 模型接入”。
3. **既有“RAG 验收”的真实范围**：种子题库加载与校验、哈希稠密+词法+RRF+断崖的确定性检索链路、Milvus REST 适配器建集合/10 条种子入库/检索命中 3 的连通性、Milvus 不可用时本地种子回退与显式降级、检索辅助出题/参考源的降级路径；**不包含**任何神经嵌入或重排模型质量验证。
4. **用户裁决（2026-12-20 10:05，m02184）**：“A 现在就补真实的 BGE-M3”。Lead-2 已按 A 方案派单 `task-13` 给 coder-2，并准备 `task-14` 修复独立评估发现的 4 P1 / 4 P2，以及 CLI 实时模式与 step_runs 节点 mode 口径问题。

## 2. 代码证据（file:line）

| 规则/主张 | 对应文件 | 实际观察 | 结论 |
| --- | --- | --- | --- |
| 稠密向量实现 | `app/services/knowledge.py:403-412` | `dense_embed()` 为 MD5 哈希投影到 64 维并 L2 归一化；docstring 明写“仅本地适配器使用，不冒充 BGE-M3” | 当前无 BGE-M3 |
| 嵌入维度 | `app/services/knowledge.py:40`（`EMBEDDING_DIM = 64`）、`:705`（`MilvusVectorStore.dim` 默认 64） | 默认 64 维 | 当前非 1024 |
| 稀疏向量 | `app/services/knowledge.py:415-422` | 词频/词法权重 `sparse_weights()`，非 BGE-M3 `lexical_weights` | 当前无 BGE-M3 稀疏 |
| 融合与重排 | `app/services/knowledge.py:504-538` | 加权 RRF 后：`rerank_score = round(0.85 * norm + 0.15 * lex, 6)`，`score = rerank_score`；随后 `cliff_cutoff` | 无 BGE-Reranker-Large，公式伪重排 |
| 本地适配器 | `app/services/knowledge.py:544-683` | `LocalSeedVectorStore`：确定性哈希嵌入 + 词法 + RRF + 断崖 | 确定性强，非语义模型 |
| Milvus 适配器 | `app/services/knowledge.py:688-1005` | 集合向量字段 `dim=self.dim`（默认 64）；`_row_of`/`load_mirror`/写入/查询均调用 `dense_embed`；稀疏在进程内镜像计算后与稠密做 RRF；未调用 Milvus `hybrid_search` | 当前无 Milvus 双索引/hybrid_search |
| 检索器工厂 | `app/services/knowledge.py:1112-1183` | `build_knowledge_retriever` 仅按 `milvus_uri` 选 Milvus/本地种子，无 embedding/rerank provider 注入点 | 无 BGE 模型挂载 |
| Settings 配置 | `app/core/settings.py:74-75`、`:118-119` | 仅 `milvus_uri`/`milvus_collection`；**无** `bge_m3_model_path`/`bge_reranker_path`/`embedding_device` 字段与读取 | 代码未读 BGE 路径 |
| 配置 YAML | `config/settings.yaml`（`grep BGE` 无命中） | `rag` 段只有 weights/rrf_k/cliff 等 | 无 BGE 配置 |

补充：`docs/MODULE_DESIGN.md:75/142/154`、`README.md:210/223/287/611` 与 `docs/PROJECT_PLAN.md:22/267/310/416` 写有 BGE-M3 双索引 / BGE-Reranker-Large / `hybrid_search` / 回退 Chroma 等表述；`app/` 中除 `knowledge.py` 的哈希/词法函数外无任何 BGE-M3 或 Rerank 模型调用。

## 3. 文档宣称与实现对照

| 宣称（README / MODULE_DESIGN / PROJECT_PLAN） | 实现 | 判定 |
| --- | --- | --- |
| BGE-M3 稠密 1024 + 稀疏 `lexical_weights` 双索引、`hybrid_search`、RRF k=60、BGE-Reranker-Large、断崖 TopK | 64 维 MD5 哈希 + 词频 + RRF + `0.85/0.15` 公式 + 断崖 | 未通过（口径失守：目标设计被写成当前实现） |
| “不可用时回退 Chroma 本地适配器” | 实际回退 `LocalSeedVectorStore`（本地种子 YAML），无 Chroma 适配器 | 未通过（表述不实） |
| `BGE_M3_MODEL_PATH` / `BGE_RERANKER_PATH` / `EMBEDDING_DEVICE` 列入 `.env.example` 环境表（README:496、MODULE_DESIGN:366） | `app/core/settings.py` 未读取这三项，代码无任何使用 | 未通过 |
| Milvus 可重建向量索引 | REST v2 适配器建集合/增/查/重建可用（M1 实测 10 条种子、命中 3） | 通过（能力本身存在，但向量是哈希 64 维） |

## 4. 既有的“RAG 验收”实际覆盖

- 已通过（历史证据，本次仅核对现存代码与测试）：`tests/test_m1_rag.py` 覆盖种子题库加载/校验、哈希/词法/RRF/断崖/过滤、Milvus 不可用回退本地种子并显式降级、配置校验等确定性行为；M1 曾以真实 Milvus（`localhost:19530`，集合 `recruit_knowledge_v1`）验证建集合、10 条种子写入、检索命中 3（adapter 级连通性）。
- 未验收（此前签收材料漏列，本次补记）：
  - BGE-M3 语义嵌入质量、1024 维真实稠密向量、稀疏 `lexical_weights`；
  - BGE-Reranker-Large 真实重排质量与排序收益；
  - Milvus 1024 维集合迁移/重建与真实检索；
  - Chroma 回退（文档提及但不存在）；
  - 真实 LLM 场景下的检索质量端到端评估（M4 评估/飞轮尚未开始）。

## 5. A/B 方案与实测成本

### 方案 A（用户 10:05 已拍板）：现在补真实 BGE-M3 稠密+稀疏 + BGE-Reranker-Large

- 权重本机已有缓存，**零下载**：
  - BGE-M3：`C:\Users\23326\.cache\huggingface\hub\models--BAAI--bge-m3\snapshots\5617a9f61b028005a4858fdac845db406aefb181`（`pytorch_model.bin` 2,271,145,830 字节，目录约 2.4 GB）
  - bge-reranker-large：`D:\ai_models\modelscope_cache\models\BAAI--bge-reranker-large\snapshots\master`（`model.safetensors` 2,239,618,772 字节，目录约 2.2 GB；`onnx/model.onnx` 仅 618 KB，不是完整 ONNX 模型，当前用不了 ONNX 路）
- 依赖：`pyproject.toml` 的 `optional-dependencies.vector` 已含 `FlagEmbedding>=1.3`（`uv.lock` 已锁 FlagEmbedding 1.4.2 + torch + transformers）；Lead-2 已执行 `uv sync --extra vector --frozen`，`.venv` 实测 `torch 2.16.0+cpu`、`transformers 5.27.1`、`FlagEmbedding` 1.4.2、`pymilvus 3.0.5` 均可导入（CPU，无 CUDA）。
- CPU 最小实测（Lead-2 探针，16 逻辑核，FP32，预热后；非正式验收）：
  - BGE-M3 加载 3.57 s；query 单条编码约 0.120–0.126 s；5 文档一批约 0.52–0.56 s；dense 维度 1024。
  - bge-reranker-large 加载 1.61 s（冷启动首次打分 1.17 s）；单对预热后约 0.226–0.233 s；5 对约 0.66–0.72 s；示例重排分 0.0398 / 0.0001 / 0.0001 / 0.0005 / 0.0611（sigmoid 归一化 0–1）。
  - 端到端检索（一次 query 编码 + 5 候选重排）预计约 0.8–1.0 s/次（CPU、不含模型首次加载）；服务常驻后首次检索含模型加载约 5–6 s。
- 工作量估计：coder-2 约 1 个实现切片（设置/Provider/本地种子与 Milvus 接线/测试/文档/smoke），Lead-2 独立门禁 + 真实 Milvus 实测 + evaluator-2 复评，按本项目节奏预计 1–2 小时内可完成首轮候选。写入真实 BGE 后需更新 README/MODULE_DESIGN 口径（Milvus 仅存稠密 1024 向量，稀疏镜像在进程内计算，不称 Milvus 稀疏索引/hybrid_search）。

### 方案 B（备选，若不引入模型）：保留确定性 RAG 并如实纠偏

- 不新增模型依赖与 4.4 GB 权重；把 README/MODULE_DESIGN/PROJECT_PLAN 中 BGE-M3 双索引/hybrid_search/BGE-Reranker-Large/Chroma 全部改为“目标设计，未实现/未验收”。
- 优点：零运行开销；缺点：语义召回仍为词面近似，不能宣称具备 BGE-M3 能力；与产品设计目标及演示口径差距大。
- 工作量：约 0.5–1 小时文档纠偏 + check_docs 回归。

## 6. 用户裁决与实施安排

- 2026-12-20 10:05 用户指令（m02184）：“A 现在就补真实的 BGEM3”。
- Lead-2 已建共享任务：
  - `task-13`：RAG 真实 BGE-M3（dense 1024 + sparse lexical weights）+ BGE-Reranker-Large + Milvus 集合 64→1024 自动重建 + 显式哈希降级 + 测试/真实 smoke/README 口径更新；完成后 Lead-2 独立门禁并打 `rag-bge-candidate-1` 交 evaluator-2 独立复评。
  - `task-14`：`fresh-eval-001` 的 4 P1 + 4 P2 + CLI 跟随 `LLM_MODE=real` + `step_runs` 确定性节点 `mode` 口径统一（task-13 之后）。
- 用户须自行在 `.env` 追加（Lead-2 不读/不改 `.env`）：
  - `BGE_M3_MODEL_PATH=C:\Users\23326\.cache\huggingface\hub\models--BAAI--bge-m3\snapshots\5617a9f61b028005a4858fdac845db406aefb181`
  - `BGE_RERANKER_PATH=D:\ai_models\modelscope_cache\models\BAAI--bge-reranker-large\snapshots\master`
  - `EMBEDDING_DEVICE=cpu`（以后有 CUDA 版 torch 可改 `cuda`）

## 7. 待办（本轮收口条件）

1. `task-13` 提交后：Lead-2 独立跑全量 pytest、m0/m1/m2/m3 契约、validate_golden --strict、check_docs_consistency、真实 BGE + 本地 Milvus smoke；通过后打 tag `rag-bge-candidate-1`，派 evaluator-2 独立复评。
2. 复评通过后：Lead-2 更新 `docs/MODULE_DESIGN.md` 的 RAG/存储口径，提交签收/复评记录，打 `rag-bge-accepted`。
3. `task-14` 随后修复独立评估项与 CLI/step_runs 口径。
4. README 与文档的 BGE-M3/Chroma 口径以实现为准统一修正，`scripts/check_docs_consistency.py` 通过。
