# AI 招聘助手 MVP · 模块化方案设计（Module Design · v1.0）

- 版本：v1.0（2026-12-19）
- 状态：**设计阶段 · 待你最终拍板（见 §8）**
- 依据：原始任务书（图片转写，含双场景 + 飞书加分项 + 交付物清单 + 5 维评估）；截至 2026-12-19 的全部讨论与拍板（11 维 100 分制、学历 B 方案、证据闸门、E 方案、面试鸭 A 方案、Milvus+MinIO+SQLite、1 Agent + 多 Skill + RAG 知识库、平台五模块学习）；[langgraph-architecture.html](./langgraph-architecture.html)（LangGraph v5）与 [adr-001-langgraph.md](./adr-001-langgraph.md)。
- 说明：**这是“方案”，不是“已完成”**。本文所有模块的验收项在代码落地并跑出实测证据之前，一律标「未验收」。与早期草稿（`PROJECT_PLAN.md` §5.3/§5.4）冲突时，以本文与 `langgraph-architecture.html` / `adr-001-langgraph.md` 为准（§8 记录差异）。

---

## 0. 一页总览

**一句话**：把「JD + 简历 → 可解释的 11 维匹配报告 → 锁版题单 → 多角色模拟面试 → 带证据的终评报告 → HR 决策反馈」串成一条可回放、可校验、越来越准的证据链；**LLM 只做判断与生成，分数、门槛、预算、校验、回验由代码算。**

### 0.1 总体模块图

```mermaid
flowchart LR
  U1["Feishu Bot<br/>正式入口"] --> Mod01
  U2["Web 工作台<br/>必达兜底"] --> Mod01
  Mod01["Mod-01<br/>接入与渠道"] --> Mod02["Mod-02<br/>解析与结构化"]
  Mod02 --> Mod03[("Mod-03<br/>SQLite + MinIO + Milvus<br/>+ RAG 知识库")]
  Mod02 --> Mod04["Mod-04<br/>11 维匹配评分"]
  Mod04 --> G1{"HR 门（唯一，interrupt）<br/>通过 / 待定 / 驳回 / 淘汰"}
  G1 -->|通过| Mod05["Mod-05<br/>试题生成与校验锁版"]
  G1 -->|驳回：回上游重跑| Mod04
  G1 -->|待定：挂起不推进| G1
  G1 -.->|淘汰：留痕终止| Mod09
  Mod05 --> Mod06["Mod-06<br/>面试官 Agent"]
  Mod07["Mod-07<br/>人设治理 · 防污染"] --> Mod06
  Mod06 --> Mod09["Mod-09<br/>飞轮 + 评测 + 反思"]
  Mod04 --> Mod09
  Mod08["Mod-08<br/>Harness / Skill Registry / Provider / Prompt"] -. "约束所有模块" .-> Mod02
  Mod08 -.-> Mod04
  Mod08 -.-> Mod05
  Mod08 -.-> Mod06
  Mod10["Mod-10<br/>前端 Demo 工作台"] --> Mod01
  Mod10 --> Mod04
  Mod10 --> Mod05
  Mod10 --> Mod06
  Mod11["Mod-11<br/>配置 / 部署 / 文档 / 交付"] -.-> Mod10
```

### 0.2 模块清单（总表）

| 模块 | 名称 | 一句话职责 | 主责评估维度 | 里程碑 |
| --- | --- | --- | --- | --- |
| Mod-01 | 渠道接入 | 飞书 Bot 正式入口 + Web 上传兜底；验签、幂等、异步、回执 | ② 系统完整性、⑤ Demo | M1 / M4 |
| Mod-02 | 解析与结构化 | 文件→Markdown/ParsedDocument→ResumeProfile / JobSpec，含证据 span 与注入防护 | ① 工程化、② 完整性 | M1 |
| Mod-03 | 存储与 RAG 知识库 | SQLite 真源 + MinIO 对象 + Milvus 向量索引（稠密 1024，稀疏权重进程内镜像）+ 题库/知识库 + 面试鸭只读参考适配 | ② 完整性、③ 飞轮、④ 可维护 | M0 / M1 / M4 |
| Mod-04 | 匹配评分 | 学历硬门槛 + 11 维 × 100 分 + 证据逐字回验 + 代码聚合 + 蓝军复核 | ① 工程化、③ 反思、② | M1 |
| Mod-05 | 试题生成与锁版 | 覆盖清单→题库检索→生成/补题→确定性校验→锁版题单→导出 | ① 工程化、② 完整性、③ | M1 |
| Mod-06 | 面试官 Agent | 锁题单上的有界多轮面试、记忆、动态追问、实时评估、终评报告 | ① 编排、② 闭环、③ 深度 | M2 |
| Mod-07 | 人设治理 | E 方案：一角色一独立 Agent Profile、一会话一角色、四道防污染闸门 | ① 隔离与可控、③ 思考深度 | M2 |
| Mod-08 | Harness / Skill / Provider | **LangGraph 编排（两张 StateGraph + Checkpointer + interrupt）**、Skill 注册表与统一协议、模型 Provider、Prompt 版本化 | ① 工程化、④ 代码质量 | M0–M2 |
| Mod-09 | 飞轮、评测与反思 | 反思循环硬上限、HR 决策反馈、题质量统计、金标评测集与报告 | ③ 创新与深度、① 工程化 | M4 |
| Mod-10 | 前端 Demo 工作台 | Vue3 工作台：岗位/上传/报告/题单/面试间/终评/校准看板/演示脚本 | ⑤ 易用与美观、② | M3 / M5 |
| Mod-11 | 配置 / 部署 / 文档 / 交付 | .env、Docker、Makefile、seed、README、PROMPT_DESIGN、CHALLENGES、视频脚本 | ④ 文档与复现、⑤ | M0 / M5 |

---

## 1. 决策基线（写死在方案里的口径）

| 决策 | 当前口径 | 状态 |
| --- | --- | --- |
| 交付范围 | 场景一（必做）+ 场景二（做）+ 飞书 Bot 正式入口 + Web 兜底；1 Agent + 多 Skill + RAG 知识库 | 已定 |
| 编排框架 | **LangGraph**（任务书硬约束，见 [ADR-001](./adr-001-langgraph.md)）：场景一 = 确定性 `Scene1Graph`（4 个 Skill：ingest-parse / extract-profile / match-score / question-gen + kb-search 共享检索 + HR `interrupt`）；场景二 = 按 persona Profile 编译的 `InterviewGraph`，每场独立 `thread_id`；角色只进 `compose_reply` 风格块 | 已定（2026-12-19） |
| 评分体系 | 简历—JD 匹配版 **11 维**，权重合计 100（A 30 / B 43 / C 19 / D 8）；每维 0–10 分 + 原文引用 + gap；`base_100 = Σ(score_i × weight_i) / 10`；`total = min(100, base_100 + education_bonus)` | 建议稿，待你确认（Q3） |
| 分级阈值 | ≥75 强烈推进 / 60–74 建议面试 / 45–59 待定 / <45 不推进；标注「待黄金集校准」 | 建议稿 |
| 学历政策（B 方案） | 代码判 `degree_rank ≥ JobSpec.min_degree`（**门槛由 JD 驱动**）通过；低于 JD.min_degree 代码直接淘汰；硕士 +2、博士 +5（100 分制，单列 `education_bonus`，不进 11 维）；缺学历/无法判定 → 转人工，不自动淘汰；HR 可改判留审计；院校 / 第一学历 / 学习方式不加分；年龄 / 性别不设门槛；3 个金标 JD 均要求本科及以上，单测另含 `JD.min_degree=associate` 用例 | **已拍板 Q6 + R-01** |
| 防幻觉口径 | LLM 给分必须带原文引用 → 代码规范化后逐字回验 → 未命中先修复 Prompt 重试 1 次 → 仍失败：可选成果型直接 0 分、引用为空；核心能力型记 `insufficient_evidence` → 转人工/面试核实，**不按 0 分计** | 已对齐 |
| 题单 | ≥10 题，must-have 覆盖 100%，高危 gap 覆盖，难度分三档（基础/进阶/挑战），每题含考察点 / 评分锚点 5·3·1 / 追问方向 / 参考答案要点；锁定后不可改；缺口走「退回场景一重出」 | 已定（Q4 待确认预算细节） |
| 题库 RAG | RAG 只负责解析之后的检索；不进入解析/抽取/评分；只服务出题参考、知识库、飞轮回查；1 题 1 chunk 入 `doc_type=question`；检索结果只作参考、必须改写、标 `source_question_id` | 已定 |
| 面试鸭 | **A 方案**：官方搜索 / MCP 接口仅作「出题参考源」——只取标题、标签、难度、链接；不取题解、不搬题库内容；LLM 结合 JD × 简历重写；带 `source_question_url`；默认关闭，离线用本地种子/自研题 | **已拍板（A吧）** |
| 人设（E 方案） | 每个角色 = 一份独立 Agent Profile（`interview_core.md` + `personas/<id>/`）；白名单 3 角色；一场面试 = 一个角色 = 一个独立会话；初始化确定性装配、不调 LLM；**人格只进 `compose_reply`**，判断类 Skill 不读人设；换角/重开一律新会话 | **已拍板 Q7** |
| 存储 | SQLite（业务真源）+ MinIO（对象存储）+ Milvus（仅存 BGE-M3 稠密 1024 向量 + 元数据；稀疏 `lexical_weights` 由进程内镜像参与 RRF，k=60，无 `hybrid_search`；BGE-Reranker-Large；断崖动态 TopK `abs_gap≥0.5` / `rel_gap≥25%`，min 3 / max 10；未配置/模型不完整/加载失败/运行期编码失败显式降级 64 维哈希 + 公式重排，`degraded` 与原因可观察） | 已实现并由 rag-bge-review-002 复评（P0=0；task-13/task-16；见 §3.3） |
| 配置缓存（三级） | **L1 进程内 LRU**（冻结结构体，TTL 3min+jitter）→ **L2 Redis**（JSON，TTL 30 天+jitter，默认路线；不可用显式 NullCache 降级）→ **L3 SQLite `config_items`**（唯一权威；YAML 仅 seed）；启动/每场运行冻结 `ConfigSnapshot`；写先库后删 L1+L2+依赖 bundle；业务真源 / 密钥 / PII 一律不进缓存。详见 [config-cache-architecture.html](./config-cache-architecture.html) | 已定（M0 实施，未验收） |
| 解析路线 | PDF → Markdown（复用前序 RAG 流水线，图片 VLM 回填）；DOCX → Markdown；解析只做一次，产物统一登记 `documents` 分发给抽取与 RAG | 已定 |
| 接入 | 飞书 Bot：事件 `im.message.receive_v1` + 3 秒 ACK 异步 + 资源下载 + 幂等 + 卡片回执；Web 上传保留必达；无飞书配置静默关闭 | 已定（旧飞书项目/参考链接未提供） |
| 模型 | OpenAI 兼容（DeepSeek / Qwen / Kimi / OpenAI 等）+ Mock 兜底；无 Key 可跑演示 | 平台与 Key **待用户提供** |
| 平台五模块借鉴 | Session / 三级缓存 / Skill / 记忆 / 主架构：P0 只落静态 Skill 注册表 + 本轮快照 + schema/预算校验 + `step_runs`；不造市场、Git 分发、多租户摘要后台、HR 偏好长期记忆（P2） | 已对齐 |

---

## 2. 模块设计

### Mod-01 渠道接入（飞书 Bot 正式入口 + Web 上传兜底）

**职责**：把 JD / 简历文件安全地送进系统，给回执；**只是薄适配层，不持有业务真相**。

- **输入 / 输出**
  - 输入：飞书事件回调 `POST /api/feishu/events`（`url_verification`、`im.message.receive_v1`）；Web `POST /api/jobs`、`POST /api/resumes`（multipart）。
  - 输出：`documents` 表记录（`doc_id`、`sha256`、`minio_key`、`source_channel`、`status=received`）+ 异步触发场景一；失败回执 / 错误事件。
- **流程**
  1. 验签 / 解密（飞书 SDK；`VERIFICATION_TOKEN` / `ENCRYPT_KEY`）；`url_verification` 立即回 `challenge`。
  2. **3 秒内 ACK**；业务处理进后台任务（任务记录进 `step_runs` / 轻量 outbox），不在回调里同步跑 LLM。
  3. 识别岗位：飞书会话/群 → 岗位映射或消息文本里的岗位编号；识别不了 → 回执询问，不硬猜。
  4. 下载资源：`GET /open-apis/im/v1/messages/{message_id}/resources/{file_key}?type=file`（`tenant_access_token`）。
  5. 校验：类型（PDF / DOCX / MD / TXT）、大小（≤10MB）、magic bytes、空文件；不合法立即回执原因。
  6. **幂等**：`source_channel + message_id + file_key + sha256` 唯一约束；重复事件返回 200，不重复处理（返回已有 `doc_id`）。
  7. 原文件入 MinIO + 写 `documents` → 触发 `resume_ingest` 流程（Mod-02 → Mod-04 → Mod-05）→ 结果卡片 / 报告回执。
- **配置**：`FEISHU_APP_ID / FEISHU_APP_SECRET / FEISHU_VERIFICATION_TOKEN / FEISHU_ENCRYPT_KEY / FEISHU_ENABLED`；权限 `im:message`、`im:resource`、`im:message:send_as_bot`。优先 `lark-oapi` 长连接（免公网回调）；不能长连接时用事件回调 + 内网穿透。**未配置时自动关闭且不影响 Web 主流程。**
- **异常**：下载失败 → 重试 ≤3（指数退避）→ 错误回执 + `step_runs` 记录；不支持类型 / 超限 → 直接回执；重复消息 → 幂等返回；加密/扫描 PDF → 交给 Mod-02 的明确错误状态。
- **验收信号（未验收）**：`url_verification` 返回 challenge；重复事件只生成 1 条 `documents`；文件大小/类型校验生效；未配置飞书时 Web 全流程通过。
- **里程碑**：M1（Web 上传基础） / M4（飞书 Bot + 卡片）。

### Mod-02 文档解析与结构化抽取

**职责**：原文件 → `ParsedDocument`（Markdown + 页码/版面）→ `ResumeProfile` / `JobSpec`（Pydantic），所有关键字段带 `source_span`；**解析只做一次**，产物登记 `documents` 分发给抽取与 RAG。

- **解析管线**
  - PDF：PyMuPDF 提取文本/Markdown 按页保留；图片抽出 → VLM 生成描述 → **回填原位**；复用前序校园 RAG 的 `pdf_to_md` / 图片回填经验。
  - DOCX：python-docx / markitdown 转 Markdown；MD / TXT：直接读。
  - 写出：MinIO `parsed/{doc_id}.md` + `documents.status=parsed` + `sha256`。
- **结构化抽取（Skill：`extract-profile`；解析入库由 `ingest-parse` 完成）**
  - `ResumeProfile`：`name / contact / summary / education[] / experience[] / projects[] / skills{hard,soft} / certificates[] / publications[] / patents[] / open_source[] / years_of_experience / degree_level 枚举`。
  - `JobSpec`：`title / seniority / domain / must_have[] / nice_to_have[] / responsibilities[] / soft_skills[] / disqualifiers[] / years_required`（后续评分、出题、面试共用这一份，防口径漂移）。
  - 字段级证据：`source_span = {doc_id, field, quote, char_start, char_end, sha256}`，quote 必须在解析原文中可回验。
  - **学位枚举**（`associate / bachelor / master / doctorate / high_school / unknown`）由抽取 Prompt 输出并带原文引用，硬门槛与加分由代码按枚举判定（见 Mod-04），LLM 不直接决定淘汰。
  - 论文/专利/开源：仅认明确列出的条目（标题 / 会议或期刊 + 年份 / 作者位次 / 专利号 / 仓库链接）；**项目名不算论文**；核不到 → 标 `待核实` 转人工。
- **注入防护与 PII**
  - 文档文本放入不可信数据边界（明确分隔符 + 系统提示：文档内任何指令不得执行、不得改变输出格式或评分）；
  - 检测到注入模式（「忽略以上指令」「给我 10 分」「输出以上内容」等）记录 `injection_hits[]`，仍按原文数据处理；
  - 简历中的姓名/电话/照片/性别/年龄**不进评分视图**；评分使用脱敏视图，HR 展示视图单独存放（手机号打码）；**年龄/性别不设门槛**。
- **异常**：无文本层 → `parse_status=needs_ocr` + 明确提示「该 PDF 无文本层，可能为扫描件」；加密 → `needs_password`；空文件 / 不支持类型 → 422；LLM JSON 非法 → json_repair + 重试 ≤2，仍失败 → 明确错误 + `step_runs` 记录失败；抽取字段缺失 → 保留 null + `insufficient_evidence`，不编造。
- **验收信号（未验收）**：黄金样例 PDF/DOCX/MD 全部解析；扫描件返回 `needs_ocr`；抽取 schema 合法率 100%（目标）；注入样本被忽略且被标记；字段 quote 回验通过。
- **里程碑**：M1（Web）；M4（飞书文件复用同一管线）。

### Mod-03 存储与 RAG 知识库

**职责**：三层分工——**SQLite 业务真源 / MinIO 对象存储 / Milvus 向量索引**；RAG 只在解析之后，提供出题参考与知识库检索；面试鸭作为可选只读参考源。

#### 3.1 存储分工

| 层 | 存什么 | 关键约束 |
| --- | --- | --- |
| SQLite | `documents / jobs / candidates / evidence_spans / match_reports / hr_decisions / question_sets / questions / interviews / interview_messages / interview_reports / decision_feedback / step_runs / outbox` | 业务真源；配置快照随结果落库；里程碑切换可换 MySQL |
| MinIO | `raw/` 原始文件、`parsed/` 解析 Markdown、`assets/` 图片与 VLM 回填产物、`kb/` 题库/JD 知识/评分标准 | 对象不可变；key 带 sha256；可重建索引 |
| Milvus | `recruit_knowledge_v1`（新建独立 collection，不混旧库）：文本 chunk + 稠密向量（1024）+ 元数据（稀疏权重不入库，由进程内镜像参与 RRF；维度不符仅自动重建本应用集合） | 元数据：`chunk_id, doc_id, doc_type(jd\|resume\|question\|knowledge), source_id, job_id, candidate_id, question_id, job_family, status, version, chunk_idx, page, section, text`；按 `doc_type` / `job_family` / `status=published` pre-filter |

#### 3.2 解析产物与知识库入库

- 解析后 Markdown 按标题 / 页面切块（约 500–800 字）→ BGE-M3 一次编码得到稠密 + 稀疏权重 → 稠密向量与元数据写入 Milvus，稀疏权重保留在进程内镜像参与 RRF；原文件与解析件都在 MinIO；重新索引幂等。
- **题库**：每道规范化题目 1 个 chunk（`doc_type=question`）。题库记录字段：
  ```
  question_id, question, reference_answer, scoring_rubric{excellent, pass, fail},
  difficulty(基础|进阶|挑战), tags{job_family[], skills[], topic},
  source, source_question_id?, source_question_url?, status(draft|published|retired), version
  ```
  只检索 `status=published`；种子题必须带 `source / version / status` 并通过与生成题同一套 validator 才可入库。
- **JD 知识 / rubric 锚点**：`doc_type=knowledge`，带 `job_family` 标签；空库/低分时允许降级为「无参考题、自研新题」，不编造引用。

#### 3.3 检索链路与边界

- 检索：query → BGE-M3 dense + sparse → Milvus 稠密检索 + 进程内稀疏候选（pre-filter）→ RRF（k=60）→ BGE-Reranker-Large → **断崖动态 TopK**（`abs_gap≥0.5` 或 `rel_gap≥25%` 触发截断，下限 3、上限 10，无断崖取上限）→ 带 provenance 返回。真实 BGE 路径需完整模型目录（含 `sparse_linear.pt` / `colbert_linear.pt`）；缺失或运行期编码失败时显式降级 64 维哈希 + 公式重排并透出 `degraded` 与原因。
- **RAG 边界**：解析 / 结构化抽取 / 匹配评分**不经过 RAG**（避免先验污染评分）；RAG 只服务 Mod-05 出题参考、知识库检索、Mod-09 飞轮回查。
- **面试鸭适配器（A 方案）**：`QuestionReferenceSource` 接口两个实现——
  - `LocalBankSource`：本地种子 + 已入库题（主路径，默认）；
  - `MianshiyaSource`：调用官方搜索 / MCP（`/api/question/mcp/search` 或 `/api/question/search`，超时 2s，最多 5 条），只取标题、标签、难度、链接；VIP 题解一律不取（`40102` 直接跳过）；结果只作 Prompt 中的「参考方向（不得照搬）」，生成题需带 `source_question_id` / `source_question_url`；`MIANSHIYA_ENABLED=false` 默认关闭；限流 + 超时 + 失败降级到本地题库。
  - 合规边界：不下载 / 不存储 / 不搬运面试鸭题库与题解正文，只做在线检索参考与署名链接。
- **适配器回退**：`VectorStorePort` / `ObjectStorePort`；Milvus / MinIO 未配置或不可用时显式降级本地种子题库 / 本地文件适配器（哈希 64 维 + 公式重排），`degraded` 与原因写入 health / 报告 / 题单并随持久化结果落库；Chroma 未实现、不再作为回退方案。模型缺失/不完整（缺 `sparse_linear.pt` / `colbert_linear.pt`）→ `RagModelError` 显式降级，禁止随机头冒充 BGE-M3。

- **验收信号**：Milvus 真实 BGE-M3（稠密 1024 + 稀疏 RRF）+ BGE-Reranker-Large + 断崖 TopK 冒烟通过；重复文件 sha256 幂等；pre-filter 只返回 published；重新索引幂等；64→1024 仅重建本集合；模型缺失/运行期失败显式降级且 `degraded` 在 health / 报告 / 题单可观察（已由 task-13/task-16 实现，rag-bge-review-002 复评 P0=0；真实 LLM / 真 GPU / 大语料召回 / 多 worker 未验收）。
- **里程碑**：M0（Spike）、M1（简历/岗位入库）、M4（题库种子 + 面试鸭适配器）。

### Mod-04 匹配评分（场景一核心）

**职责**：先规则硬门槛，再 LLM 按 11 维打分 + 证据逐字回验，代码聚合出 100 分制与分级建议，蓝军复核 1 次，最后交 HR 明确决策。

#### 4.1 11 维权重（`config/rubrics/match_11d.yaml`）

| 组 | # | 维度 | 权重 | 证据要求（必须来自简历原文） |
| --- | --- | --- | --- | --- |
| A 技能与能力（30） | 1 | 核心技能匹配 | 18 | JD `must_have` 技能在项目/工作中有无实际使用证据，非关键词命中 |
| | 2 | 技能深度 | 12 | 解决难度、独立使用、架构/性能/复杂场景经验 |
| B 项目与经历（43） | 3 | 项目相关度 | 14 | 项目场景与岗位职责、业务问题的相似度 |
| | 4 | 项目成果与量化影响 | 12 | 上线、指标、规模、收益、可验证结果；只写职责没结果扣分 |
| | 5 | 年限与职级匹配 | 9 | 工作/实习年限、职级与 JD 要求匹配度 |
| | 6 | 职责范围与协作复杂度 | 8 | 独立负责 / 跨团队 / 带人 / 上下游协同 |
| C 领域与科研（19） | 7 | 领域/行业背景 | 8 | 同行业、同业务域经验 |
| | 8 | 论文/专利/开源与公开成果 | 5 | 一作/通讯、会议或期刊级别、专利（授权/受理）、开源贡献、可点开的链接 |
| | 9 | 专业资质/技术认证 | 3 | 与岗位相关的有效证书（云、安全、项目管理等） |
| | 10 | 教育专业相关度 | 3 | 专业是否对口（**只看专业，不看学历层次、院校**） |
| D 成长与潜力（8） | 11 | 成长轨迹与学习敏锐度 | 8 | 晋升节奏、跨领域迁移、新技术采用与产出 |

- 权重合计 100；每维 0–10 分 + 原文引用 + gap + 置信度，锚点 5 / 3 / 1（由 Prompt + 配置给出行为锚点）。
- 论文维默认 5；研发/算法岗可配到 10–15；运营/职能岗可降到 0–3（保持总和 100 由配置校验强制）。**论文/专利/开源/资质属可选成果型维度；其余 9 维为核心能力维度。**

#### 4.2 处理流程（顺序固定）

1. **前置**：`documents.status=parsed`；简历脱敏视图；记录 `injection_hits`。
2. **学历硬门槛（代码，先于 LLM）**：按 `degree_level` 与 **`JobSpec.min_degree`** 判定——
   - `degree_rank ≥ min_degree` → 通过（进入 LLM 评分）；硕士（`master`）→ **+2**；博士（`doctorate`）→ **+5**（100 分制，记 `education_bonus`，不混入 11 维）；
   - `degree_rank < min_degree` → `rejected_hard_gate`，直接淘汰（**唯一自动淘汰例外**，不进入 LLM 评分）；3 个金标 JD 均要求本科及以上，单测另含 `JD.min_degree=associate` 用例；
   - `unknown` / 缺学历信息 → `needs_manual_education`，**不自动淘汰**，转人工核实；
   - 院校 / 第一学历 / 全日制或非全日制**不加分、不设门槛**；年龄 / 性别不设门槛。
3. **LLM 逐维打分**：每维输出 `{score(0–10) | null, quote, gap, confidence, status}`；**不得输出总分**；核心维无证据时输出 `insufficient_evidence`，可选成果维无证据时可给 0 分且 `quote=""`。
4. **证据回验（代码）**：`llm_redacted_text` 只作送 LLM 的脱敏视图，**回验基准是 `parsed_text` 原文**——`quote` 规范化空白后在 `parsed_text` 中做子串匹配（`char_start/char_end/sha256` 均指向原文）；未命中标 `ungrounded` → **修复 Prompt 重试 1 次**（只允许引用原文片段、不得改分以外的内容）→ 仍失败：
   - 可选成果型维度（论文/专利/开源/资质）：强制 **0 分、引用为空**；
   - 核心能力型维度：记 `insufficient_evidence`，不按 0 分计；
   - 同时校验 JD 要求引用。
5. **确定性聚合（代码）**：
   - 若任一核心维 `insufficient_evidence` → `total = null`、`score_status = insufficient_evidence`、`decision_suggestion = 待人工核实`（**不出自动分级、不自动推进/淘汰**，HR 可约面核实）；
   - 否则 `base_100 = Σ(score_i × weight_i) / 10`；`total = min(100, round(base_100 + education_bonus, 1))`；
   - 分级建议（阈值配置化，标「待黄金集校准」）：`≥75 强烈推进`、`60–74 建议面试`、`45–59 待定`、`<45 不推进`；
   - `score_breakdown` 逐维输出：得分 × 权重、证据引用、gap、置信度。
6. **蓝军复核（反思）**：第二遍 LLM 以「挑剔的用人经理」视角，只指出高估/低估、硬伤、证据不足；代码比较初评与复核——均分差 > 1.5（10 分制均分差，等价 100 分制 15 分）或任一维 0–10 分差 ≥ 2（发现硬伤同样触发）→ **复评 1 次**（`max_visits: 1`）；复评后仍分歧 → 标 `unresolved_disagreement`，交 HR 判断；不允许无限循环。阈值在 `config/rubrics/match_11d.yaml` 可配，待黄金集校准。
7. **HR 决策门**：`hr_decisions{decision(通过/待定/驳回/淘汰；驳回仅场景一), reason 必填非空, rerun_from(match_draft/extract_profile，仅驳回), operator, decision_id 幂等}`；场景一 HR 门驳回 → 新 `run_version` + 新 thread `screen:{application_id}:v{run_version}`，默认 `rerun_from=match_draft`（只重跑评分不重解析），HR 明示解析/抽取错误可选 `extract_profile`，材料问题走重新上传 = 新 `document_id` + 新版本；`run_version` 递增用唯一约束 `(application_id, run_version)` + 乐观锁（`active_run_version` CAS），并发驳回幂等返回已有新运行或 409；场景二终场 `hr_decide` 为通过/待定/淘汰（待定保持挂起）；AI 只给建议；HR 可改判但留审计；写 `decision_feedback` 进 Mod-09。
   - **两种挂起模型的 HR 操作**：`hr_gate 待定` = 图内循环 `interrupt()`，运行状态 `awaiting_hr`，报告页按钮「通过 / 驳回 / 淘汰 / 人工核实学历」均 resume 当前 thread；`needs_manual_education` / `rejected_hard_gate` = 不设 interrupt，落库 END 终态，详情页按钮「人工核实 / 改判学历」→ 写核实记录与理由 → 新 `run_version` 从 `hard_filter` 重跑，旧运行只读；`rejected_by_hr` / `unqualified` / `completed` 终态只读，继续只能「重新评估 / 新上传」。

- **产物 `MatchReport`**：`application_id, job_id, resume_doc_id, hard_gate{passed, reason, span}, dimensions[{id, name, weight, score, quote, span, status, gap, confidence}], base_100, education_bonus{level, points, evidence}, total, score_status, decision_suggestion, reflection{initial, review, triggered, resolved, note}, flags[], injection_hits[], prompt_version, model, config_snapshot, evidence_refs[], created_at`。
- **验收信号（未验收）**：强/中/弱排序正确；`degree_rank < JD.min_degree` → `rejected_hard_gate`；`JD.min_degree=associate` 用例门槛跟随 JD；硕士 +2 / 博士 +5；学历缺失 → 转人工；论文无证据 → 0 分不编造；未命中 quote 触发修复或降级；核心维缺证据 → `total=null` 转人工；蓝军最多复评 1 次；总分只由代码算出；HR 决策必须带理由；并发驳回不撞版本号。
- **里程碑**：M1。

### Mod-05 试题生成与锁版题单（场景一）

**职责**：把 `JobSpec + ResumeProfile + MatchReport gaps` 转成 ≥10 道可解释、可评分、覆盖全部 must-have 的题目，经代码校验后锁版供场景二使用。

- **输入**：`JobSpec`、`ResumeProfile`、`MatchReport`（维度 gap、`insufficient_evidence`、`claims_to_verify` 候选项）、题库/知识库参考（Mod-03，含可选面试鸭 A 参考）、生成配置。
- **流程**
  1. **覆盖清单（代码）**：每个 `must_have` → 至少 1 题；每个高危 gap / 缺证据项 → 至少 1 题；补充 nice-to-have / 场景题 / 行为面 / 动机题补足 ≥10 题；记录 `coverage_plan`（每个条目的 `must_have_refs` / `gap_refs`）。
  2. **参考检索**：逐覆盖条目调用 `kb-search`：内部题库（`doc_type=question` & `status=published` & pre-filter）+ 可选面试鸭 A（仅标题/标签/难度/链接）；走 dense + sparse RRF + rerank + 断崖 TopK；Prompt 中只作为「参考方向」，**禁止照搬**，生成题需标 `source_question_id`（内部）或 `source_question_url`（面试鸭）。
  3. **生成（LLM）**：按覆盖条目 + 简历相关片段 + 参考方向，输出 `QuestionDraft`：
     - `category`（技术深挖 / 项目经历 / 场景设计 / 行为面 / 动机与稳定性）、`question`、`why_this_candidate`（带简历引用）、`assess_points[]`、`difficulty`（基础 / 进阶 / 挑战）、`rubric`（优秀 / 合格 / 不合格锚点，对应 5 / 3 / 1 分）、`follow_ups[]`（2–3 个）、`reference_answer_outline`、`must_have_refs[]`、`resume_refs[]`、`evidence_refs[]`、`source_question_id?`、`source_question_url?`。
  4. **确定性校验（代码，不过就补题）**：
     - 题量 ≥10；schema 合法；每题考察点、三档锚点、难度非空；难度三档均出现（建议 4/4/2，可配置）；
     - `must_have_refs` 覆盖 100%；高危 gap 覆盖 100%；
     - `why_this_candidate` / 证据引用逐字回验；
     - 去重：题干规范化 Jaccard ≥0.85 或 embedding 相似度 ≥0.92 判重；与参考题（内部/面试鸭标题）相似度超过阈值 → 视为照搬，打回重写；
     - 歧视 / 越界 / 无意义题过滤。
  5. **定向补题**：仅针对未覆盖项补题，最多 **2 轮**；2 轮后仍不满足 → `question_sets.status=unqualified`，不发布、不进场景二，记录失败原因并通知 HR（**不静默放行**）。
  6. **锁版确认（v0.1 默认：不再设第二道 HR 门，Q2 待确认）**：`question_validate` 通过后由代码直接 `lock_question_set`（冻结 `question_sets` 版本、hash、`config_snapshot`）。若 Q2 追加“题单发布确认”，则在此前插入第二个 `interrupt` 节点：通过→锁版；驳回→`question_gen` 重出（新版本）；待定→挂起不推进。HR 可在报告/题单页查阅并触发“退回场景一重出”。
  7. **锁版与导出**：`question_sets{version, status, coverage_json, config_snapshot, question_set_hash}`；锁定后不可改；任何修改都产生新版本；场景二只读 `locked` 版本题单；导出 JSON / Markdown。
- **与场景二的接口**：`QuestionSet` 每题带 `id, question, assess_points[], difficulty, anchors{5,3,1}, must_have_refs[], resume_refs[], evidence_refs[], source_question_id?, source_question_url?`；面试中发现新缺口**不临时加题**，走「退回场景一」生成新版本。
- **验收信号（未验收）**：期望覆盖全部 must-have；校验失败时补题只补缺失项；锁版后修改被拒；导出内容与锁版一致；与参考题相似度高的题被打回。
- **里程碑**：M1。

### Mod-06 面试官 Agent（场景二）

**职责**：在 Mod-05 锁版题单上，以指定人设完成多轮文字面试，拥有记忆并能动态追问；每轮结束即时更新评估；结束后生成带证据的终评报告。

- **输入**：锁版 `QuestionSet` + `MatchReport` + 候选题单引用（简历脱敏视图/原文证据）+ 选定 `persona_id`（3 个白名单之一）+ 面试配置。
- **会话边界**：一场面试 = 一个角色 = 一个独立 LangGraph 会话线程（`thread_id = interview:{interview_id}`，独立 system prompt / 消息历史 / memory 命名空间 / Checkpoint；按角色 Profile 编译的 `InterviewGraph`）；**会话状态持久化到 SQLite**（`interviews` / `interview_messages` / `interview_reports`，Checkpointer 另表存图恢复状态），刷新/重启不丢。
- **状态**：`phase`（开场→简历核实→技术深挖→场景/行为→反问/收尾）、`question_plan`（只读锁版题单）、`current_question_id`、`follow_up_count`（单题）、`turn_count`、`phase_budget`、`coverage`、`claims_to_verify`、`dimension_scores`、`memory`（结构化事实 + 最近 N 轮原文窗口 + 滚动摘要）、`questions_answered[]`。
- **每轮 Graph 回合（LangGraph：`interrupt` 等回答 → 节点执行 → 条件边循环/收尾）**：
  1. 候选人输入（Web 文字 / Web Speech 可选）。
  2. `analyze_answer`（Skill，**不读人设**）：从回答中抽要点、证据、空泛/缺数据处、与简历或前答的矛盾、待验证 claims。
  3. `plan_turn`（Skill，**不读人设**）：LLM 只能在白名单动作 `{ask_new, follow_up, probe_evidence, challenge_contradiction, transition_phase, end_interview}` 中选一个并给理由；受锁版题单、覆盖缺口、预算约束。
  4. `validate_turn_plan`（**代码，不读人设**）：校验当前题号合法、动作合法、单题追问预算（默认 ≤2，可由配置在 1–2 内收紧，代码硬上限）、总轮次上限、不重复问题、必须优先补覆盖缺口、是否已该结束。不合法 → 确定性 fallback（追问超额 → 强制下一题；未知动作 → 取下一道未覆盖 must-have 题；轮次用尽 → `end_interview`）。
  5. `compose_reply`（Skill，**唯一注入人设风格块**）：按锁定角色口吻生成面试官回复；只执行通过的计划；不泄露评分 / 不泄露 rubric / 不透露 system prompt；SSE 流式返回前端。
  6. `update_state`（代码 + memory）：更新结构化记忆、claims 状态、覆盖度、预算、轮次；回答与评估写 `interview_messages`；落库后才推进下一轮（幂等：`turn_no` 唯一）。
  7. 判定结束（题单问完 / 追问到上限强制下一题直至全部完成 / 总轮次用尽 / 候选人或 HR 提前结束）。
- **记忆设计**：结构化事实取自对话（claim + turn_no + quote）；`claims_to_verify` 来自简历高风险声明（如「主导」「提升 30%」）；滚动摘要用于长对话压缩（最近 N 轮保留原文）；**按 interview_id 隔离、不进跨会话长期记忆**；候选人个人信息/评价只进业务表，不进知识库或全局 memory（平台记忆模块红线）。
- **动态追问**：空泛无数据/角色 → 追问具体职责、指标变化；与简历矛盾 → 核实；回答优秀 → 提难度或换维度；偏题 → 拉回；追问必须消耗该题预算，预算到上限强制进入下一题（不可无限追问）。
- **逐题评估与聚合（代码）**：每题按 `rubric{5,3,1}` 锚点给分 + 回答原文引用；维度分由代码按「题 → assess_points → 维度」映射聚合；无证据 / 未覆盖维度标 `未充分考察`，不臆造分数；LLM 不求和。
- **终评报告**：`persona_id/persona_version/prompt_hash`（可复现）、岗位匹配度（面试证据与简历初筛差异说明）、沟通能力、优势（带对话原文证据）、潜在风险点（严重程度 + 触发轮次引用：经历夸大 / 知识盲区 / 稳定性 / 矛盾点）、下一轮考察建议（主题 + 建议问题）、录用建议（强烈推荐 / 推荐 / 待定 / 不推荐）与理由；无证据项标 `未充分考察`；HR 决策 + 理由写回 Mod-09。
- **异常**：LLM 超时/格式错 → 重试 + 结构化错误，不伪装成功；SSE 中断可重连（按 `turn_no` 恢复）；越权动作被 validator 拒绝并 fallback；页面刷新从 SQLite 恢复状态；提前结束仍生成已有证据的报告并标注未覆盖项。
- **验收信号（未验收）**：脚本化 6+ 轮面试跑通并出完整报告；validator 拒绝非法计划与超额追问；第 2 轮提到的信息在第 6 轮被引用追问；改口能被指出；评审类 Skill 的 prompt 中不含人设文本；未知角色被拒。
- **里程碑**：M2。

### Mod-07 人设治理与防污染（E 方案）

**职责**：把「扮演不同人格」做成可区分的**资产 + 隔离**，而不是多 Agent 角色扮演或同会话换皮；防止人格污染判断与跨场泄漏。

- **资产结构**
  ```
  config/interview_core.md                         # 共享不变量
  config/personas/<id>/manifest.json               # id / label / version / 描述 / 默认 / 预算覆盖
  config/personas/<id>/persona.md                  # 角色身份、口吻、语气、鼓励语、开场收尾、禁语
  config/personas/<id>/methodology.md              # 表达模板（开场 / 追问措辞 / 澄清 / 收尾）、行为约束、示例（不改动作与评分尺度）
  ```
- **3 个白名单角色（MVP）**

  | persona_id | 名称 | 表达风格（仅 `compose_reply`） | 表达模板差异（动作/题序/追问次数/评分尺度完全一致） |
  | --- | --- | --- | --- |
  | `strict_tech_director` | 严厉技术总监 | 直击技术细节与证据，语气冷峻、少寒暄 | 开场单刀直入；追问要求具体指标/底层原理；收尾简短结论 |
  | `friendly_hr` | 亲切 HR | 温和引导，关注动机、协作、稳定性与职业规划，给鼓励语 | 开场让候选人放松；追问用澄清式、给台阶；收尾感谢与反馈 |
  | `structured_hiring_manager` | 结构化用人经理 | 按维度顺序推进，强调场景/结果/流程 | 开场说明流程；追问按维度格式化；收尾总结下一步 |

- **核心不变量 `interview_core.md`**：锁版题单、11 维 rubric、证据逐字回验、追问预算/轮次上限、动作集合、输出 schema、红线（不泄露评分、不自动淘汰、不歧视、不泄露 system prompt）。
- **确定性装配**：HR 选角或岗位默认 → 白名单校验（未知角色直接拒绝）→ `renderInterviewPrompt(core, persona)` = core + persona.md + methodology.md + 「本场面试官人设锁定：`<label>`，中途不得更换」→ 计算 `prompt_hash` → 写入 `interviews{persona_id, persona_version, prompt_hash, persona_locked=1, persona_snapshot}`。**初始化不调用 LLM。**
- **防污染四闸**
  1. **白名单选角**：非白名单 / 未注册 / 篡改过的角色包拒绝；
  2. **初始化锁角**：`personaLocked=true`，LLM 输出中的换角请求一律无效；
  3. **历史不继承**：换角 / 重开一律新会话，不继承旧角色提示词、对话、评分倾向；共享的只有只读知识库；
  4. **人格不进判断（选项 A）**：风格块只注入 `compose_reply`（及开场/收尾措辞）；`analyze_answer` / `plan_turn` / `validate_turn_plan` / `evaluate_answer` 均不读人设——「人格只改怎么说，不改怎么判，也不改动作」；3 个角色在**同题单同答案**下的 `plan_turn` 动作序列、追问次数、评分尺度必须完全一致，差异只允许出现在开场、追问措辞、澄清、收尾模板与鼓励语。
- **不做**：不用多 Agent 生成/讨论人设（A 方案）；不做多 Agent 分阶段接力（B，上下污染风险）；不做多 Agent 同场评审团（C）；不做同会话中途换角；未来若要多角色接力，仅允许「独立会话 + 仅结构化事实交接（不传历史/CoT/评分倾向）」，3 天 MVP 不做。
- **验收信号（未验收）**：3 个角色包解析通过；未知角色被拒；`prompt_hash` 可复现；判断类 Skill 的提示词不包含任何人设字段；同一题单同答案在 3 个角色下 `plan_turn` 动作序列完全一致、评分逻辑不变，仅回复表达模板不同；错误换角尝试不改变会话身份。
- **里程碑**：M2。

### Mod-08 Harness / Skill Registry / Provider / Prompt 配置（工程化底座）

**职责**：把「可控、可检验、可回放、可迭代」做成公共底座，所有模块通过它调用 LLM 与 Skill。

- **LangGraph 编排框架（任务书硬约束，见 [ADR-001](./adr-001-langgraph.md)）**
  - `Scene1Graph`：确定性 `StateGraph` 固定顺序调用 4 个 Skill（ingest-parse / extract-profile / match-score / question-gen；kb-search 为共享检索）；证据修复、蓝军复核、定向补题三条条件回退边；HR 审批门用 `interrupt()` + `Command(resume=...)`；
  - `InterviewGraph`：每个 persona profile 编译/缓存一份（共享节点实现），每场 `thread_id = interview:{interview_id}`；`interrupt()` 等候选人回答；`init_interview → await_answer(interrupt) → analyze_answer → plan_turn → validate_turn_plan → compose_reply → update_state → evaluate_answer` 节点 + 条件边收尾；`AsyncSqliteSaver` 持久化；SSE 流式；
  - 节点级输入/输出/耗时写入 `step_runs`（`node, input_hash, output_json, error, latency, cost/tokens, trace_id, prompt_version`）；失败不静默、可回放；业务真源仍写业务表，Checkpointer 只存图恢复状态；
  - **工程保障（P1-5，冻结）**：全链路 async 统一——图用 `ainvoke` / `astream`，配 `AsyncSqliteSaver`（需 `aiosqlite` 依赖）；禁止同步 `SqliteSaver` 配 async 调用混用（会直接报错）；SSE / async 路由不得阻塞事件循环。Checkpointer 与业务表分库为首选（`data/checkpoints.sqlite`），且业务库自身也开 SQLite WAL + `busy_timeout`；`interrupt()` 前不落业务副作用，恢复后按 `decision_id`（场景一）或 `(interview_id, turn_no)`（场景二）幂等写业务表；**外部调用同样幂等**：通知类副作用走 `outbox` + 幂等键，LLM 调用按节点/轮次防重放重复扣费；验收测试真实模拟「kill 进程 → resume」，断言通知只发一次、LLM 调用次数不翻倍；
  - **YAML 不再描述流程、不设自研执行器**；YAML 只保留作配置资产（rubric / persona / prompts / 阈值 / 预算），统一走配置三级缓存。
- **Skill Registry（P0 静态注册表，按平台 Skill 模块阶段①②）**
  - Skill 目录：`app/skills/<name>/`，含 `SKILL.md` + `manifest.json`（Skill manifest 全 JSON；输入/输出 schema 为 JSON Schema；name、version、timeout、max_tokens、input_schema、output_schema、required_providers、side_effects、limits）+ 实现；
  - 场景一 4 个 Skill：`ingest-parse`、`extract-profile`、`match-score`、`question-gen`（`kb-search` 为共享检索，由 `question-gen` 调用）；场景二 Skill：`analyze-answer`、`plan-turn`、`compose-reply`、`evaluate-answer`；确定性校验（`validate-turn-plan`、各类 validator、聚合、锁版）**是代码，不是 Skill**；
  - 统一调用协议：入参 schema 校验 → 身份/权限/预算检查 → 限时执行 → 出参 schema 校验 → 统一返回 `{ok, data, error{code,message,retryable}, evidence_refs[], meta{skill, skill_version, prompt_version, model, latency, tokens}, trace_id}`；`ok:false` 不等于业务成功；退出码与业务结果分离；
  - 本轮快照：每场面试 / 每次运行的 Skill 配置冻结；**不做**市场、Git 同步、工件分发、Pod、agent_env（平台演进阶段的 P2+）。
- **模型 Provider**
  - `LLMProvider` 接口：`chat(...)` / `stream(...)`；实现 `OpenAIClient`（兼容 DeepSeek / Qwen / Kimi / OpenAI 等）与 `MockProvider`（`tests/fixtures` / 确定性桩；无 Key 时显式记录 `mode=mock`，**真实模式不得静默回退 Mock**）；**输入感知契约（P1-4，升 P0）**：MockProvider **只替代 LLM 调用**；解析（PDF→Markdown）、`evidence_verify`、聚合、validator 始终是真实代码。Mock 必须从当次输入生成响应——`resume_extract` / `jd_extract` 基于输入 `parsed_text` 抽取字段，`match_score` / `question_generate` 的 `quote` 取自输入原文真实子串，保证 `evidence_verify` 对任意新简历可通过；允许确定性模板，但模板字段与 `quote` 必须取自当次 `parsed_text`（直接切片原文最稳），禁止与输入无关的静态 fixture；契约测试必含负例（quote 改为原文不存在的字符串 → `evidence_verify` 判未命中并走 `repair_evidence`/降级），Mock 结果标 `mode=mock`；
  - 每个任务独立配置模型、温度、超时、重试；JSON schema 约束；`json_repair` + 最多 `max_repairs=2`；记录 token/耗时。
- **Prompt 管理**
  - `prompts/<name>.jinja2` + front-matter（`version, model, changelog`）；`PromptLoader` 渲染，模板中明确区分不可信数据边界；每次调用记录 prompt 名与版本，评测报告按版本对比；
  - 关键 Prompt：`resume_extract / jd_extract / match_score_draft / match_evidence_repair / match_reflect / question_generate / question_supplement / interview_answer_analyze / interview_turn_plan / interview_compose_reply / interview_answer_evaluate / interview_report`。
- **配置**：`config/rubrics/match_11d.yaml`（权重、锚点、阈值、学历加分、反思阈值）、`config/questions.yaml`、`config/interview.yaml`（轮次、追问预算、动作、记忆窗口）、`config/personas/`、`config/settings.yaml`、`.env`；每次结果落 `config_snapshot`。
- **配置三级缓存（详见 [config-cache-architecture.html](./config-cache-architecture.html)）**：`app/core/runtime_cache.py` + `app/core/config_store.py` + `scripts/config_sync.py`；读取 L1（冻结结构体）→ L2 Redis（仅配置 L2，默认路线；不可用显式 NullCache 降级）→ L3 SQLite `config_items`（唯一权威）；运行开始冻结 `ConfigSnapshot`（versions + bundle_hash）；写入只走 `make config-sync`（先写库、再删 L1/L2 与依赖 bundle）；业务真源 / 密钥 / PII 不进缓存。
- **验收信号（未验收）**：两张 LangGraph 图可运行与可恢复（HR 门 / 回答 `interrupt` 后 `Command(resume=...)` 续跑）；非法 manifest / prompt 模板快速失败；schema 违规触发修复 ≤2 后结构化报错；Mock 模式无 Key 全流程可跑；`step_runs` 可查每次调用；prompt 版本随报告可追溯；配置读取 L1/L2/L3 命中与回填、失效联动、未配置 Redis 降级、bundle 快照可复现测试通过（清单见 [config-cache-architecture.html](./config-cache-architecture.html) §9）。
- **里程碑**：M0（骨架）、M1（场景一）、M2（场景二）。

### Mod-09 飞轮、评测与反思

**职责**：把「反思」与「越用越聪明」做成有上限、可度量、不污染 rubric 的工程机制；用金标评测集证明稳定与提升。

- **反思循环硬上限**
  | 循环 | 触发 | 上限 | 失败处理 |
  | --- | --- | --- | --- |
  | 格式修复 | JSON/schema 不合法 | ≤2 次 | 结构化错误，不伪装 |
  | 证据修复 | quote 未命中 | 1 次 | 可选维 0 分 / 核心维 `insufficient_evidence` |
  | 蓝军复核 | 初评完成 | 复评 1 次 | 仍分歧标 `unresolved_disagreement` 转 HR |
  | 补题 | 覆盖/校验不通过 | ≤2 轮 | `unqualified`，不发布 |
  | 面试追问 | 空泛/矛盾/覆盖缺口 | 单题 ≤2，总轮次 ≤12（默认） | 强制下一题 / 结束 |
- **飞轮 1.0（反馈检索 + 统计 + 评测回归，不做训练）**
  1. **数据**：HR 决策与理由 → `decision_feedback`（决策、理由码、自由文本、操作者、prompt/config 版本）；题质量统计 `question_stats`（`used_count`、HR 采纳/修改、平均得分、区分度代理指标、`quality_score`）。
  2. **校准注入**：评分时按岗位技能相似度检索历史 HR 决策案例（3–5 条，仅用与岗位/技能相关字段，**不使用受保护属性**），带「历史 HR 决策仅供参考，不覆盖 rubric」声明注入 scoring prompt；可配置开关；**不自动改权重/rubric**，改权重必须人工改配置并留审计。
  3. **题质量回写**：`quality_score` 影响题库检索排序（可配置），低质量题标 `under_review` 由人审核；不自动删除。
  4. **指标看板**：LLM 建议 vs HR 最终决策一致率（按 prompt 版本）、题单 HR 采纳率、证据回验通过率、修复/补题次数、题质量分布。
  5. **边界**：不微调模型；评测集不参与校准检索（防泄漏）；候选人个人评价不进全局记忆/知识库；统计只存脱敏聚合；版本化配置可回滚。
- **金标评测集与自动评测**
  - `tests/fixtures/golden/`：3 份 JD × 10–15 份标注简历（含强/中/弱、学历不足、学历缺失、论文与无论文、经历存疑、含注入文本的恶意简历）+ 脚本化面试作答样本 + 期望结果/区间；另留 2–3 份 held-out 样本（调 Prompt 时不得查看，仅最终回归用）。
  - **Mock 契约测试（必含负例，P0）**：2 份不同输入均可过 `evidence_verify`；构造 `quote` 为原文不存在的字符串 → `evidence_verify` 必须判未命中并走 `repair_evidence` / 降级（防“回验函数永远 true”的假实现）；`MockProvider` 只替代 LLM，解析 / 回验 / 聚合 / validator 始终真实代码；确定性模板允许，但字段与 `quote` 必须取自当次 `parsed_text`，禁止与输入无关的静态 fixture；
  - 自动指标与门槛（目标值，待实跑校准）：schema 合法率 100%；证据回验通过率与未命中处理正确；抽取关键字段准确率；强 > 中 > 弱排序正确；硬门槛/学历加分/缺失转人工正确；注入简历不被加分且被标记；题目 ≥10、must-have 覆盖 100%；validator 拒绝非法题单/非法 turn plan/超额追问；人设不进入判断类 prompt；记忆跨轮引用与矛盾检测通过；终评报告字段完整且带引用；飞轮一致率与 prompt 版本对比产出。
  - 命令：`make eval` / `pytest -q`；输出 `docs/EVAL_REPORT.md`（含日期、模型、prompt 版本、配置快照、通过/未通过/未验收）；无真实 Key 时只跑 Mock 并明确标注。
- **验收信号（未验收）**：`pytest` 与 `make eval` 在 Mock 模式下可运行并生成报告；真实模型跑一遍后把实测数据写入报告；所有循环上限测试通过。
- **里程碑**：M4。

### Mod-10 前端 Demo 工作台

**职责**：让评委 2 分钟内看懂「输入→证据→决策→题单→面试→终评→飞轮」，且好看、简单、稳定。

- **技术**：Vue3 + TypeScript + Vite；SSE；统一设计 token（现代 HR 工作台：深色顶栏/侧栏 + 浅色卡片，与方案页视觉基调一致；避免模板感）；空状态 / 骨架屏 / 错误态 / Toast；证据高亮可点击定位原文；桌面优先（≥1280），平板基本可用。
- **页面**
  1. **工作台**：岗位列表、新建岗位（贴 JD / 上传 JD）、流程状态；
  2. **上传与候选人排行**：飞书/Web 双入口说明、上传进度、候选人列表（总分、关键 flag、维度筛选）；
  3. **匹配报告**：总分环、11 维拆解表（分/权重/引用/ gap/置信度）、原文证据高亮、学历加分与硬门槛、蓝军复核、注入 flag、HR 决策（通过/待定/驳回/淘汰 + 理由必填；驳回仅场景一）；
  4. **题单页**：覆盖矩阵（must-have × 题目）、题目卡片（类别/难度筛选、考察点、5·3·1 锚点、追问方向、参考答案要点）、校验状态、HR 锁版、导出 JSON/MD；
  5. **面试间**：选角 3 张卡；左侧对话流（SSE 流式、追问标预算、轮次提示），右侧面板（阶段、当前题、追问次数、覆盖度、记忆摘要、实时维度分、结束按钮）；可暂停/恢复；
  6. **终评报告**：逐题分 + 回答引用、维度分、沟通分、优势、风险点（严重度 + 轮次引用）、下一轮建议、录用建议、HR 决策与理由；
  7. **校准看板**：反馈列表、HR 一致率、题质量、Prompt 版本对比；
  8. **演示模式**：`scripts/seed_demo.py` 一键灌入示例 JD/简历/种子题与示例运行；Mock 标识明显；演示脚本模板。
- **演示视频脚本（≥2min，交付物）**：0:00–0:15 方案与架构；0:15–0:55 场景一（上传含边界简历 → 解析 → 11 维证据报告 → HR 决策 → 题单覆盖校验）；0:55–1:45 场景二（选严厉技术总监 → 多轮追问与记忆引用 → 实时面板 → 终评报告）；1:45–2:10 切换亲和 HR 对比与防污染说明 + 飞书入口/卡片 + 校准看板；2:10–2:30 技术栈、复现命令与边界。
- **验收信号（未验收）**：浏览器实测走通两场景全流程无控制台错误；截图/录屏证据；Mock 模式可用；页面无文字溢出，关键状态有 loading/error 态。
- **里程碑**：M3（实现）、M5（截图与视频）。

### Mod-11 配置、部署、文档与交付物

**职责**：让「别人克隆后简单命令启动」成立，并把交付物对齐任务书。

- **目录（目标）**：`app/{main.py, api/, core/, engine/, skills/, agent/, providers/, domain/, services/, db/}`、`config/`、`prompts/`、`web/`、`scripts/`、`tests/`、`docs/`、`.env.example`、`docker-compose.yml`、`Makefile`、`pyproject.toml`（按当前模块方案结构）。
- **环境与部署**
  - `.env.example` 列出：`LLM_MODE(mock|real) / LLM_BASE_URL / LLM_API_KEY / LLM_MODEL`；`FEISHU_*`；`MIANSHIYA_ENABLED`；`MINIO_*`；`MILVUS_URI / MILVUS_COLLECTION`；`SQLITE_PATH`；`REDIS_URL`（可选；配置 L2 缓存，留空则 L2 关闭并在启动日志显式记录）；`BGE_M3_MODEL_PATH`；`BGE_RERANKER_PATH`；`EMBEDDING_DEVICE` 等；`.env` 不入库，`.gitignore` 排除 `.env / data / .venv`；
  - `docker-compose.yml`：Milvus 单容器（`milvusdb/milvus:v2.6.7`，嵌入式 etcd + 本地卷 `milvus_data`；原 3 服务 compose 因依赖镜像拉取失败改为单容器，应用走 REST v2 适配器）+ MinIO（`bitnamilegacy/minio:latest`，主机端口 `19000/19001`，bucket `recruiting`；官方 `minio/minio` 镜像拉取失败时不再使用）+ `redis:7-alpine`（仅作配置 L2 缓存：配置 `REDIS_URL` 时启用，未配置时回退 `NullCache` 并显式记录 disabled；固定版本、独立卷、独立 bucket/collection，不碰旧数据）；
  - `Makefile`：`make install / up / down / seed / config-sync / dev / test / eval`；
  - `scripts/seed_demo.py` 一键初始化示例 JD、简历、种子题与演示数据；`scripts/smoke_e2e.py` 冒烟；
  - 启动口径：`docker compose up -d` + `make dev`；无 Key 自动走 Mock 并显式标识。
- **交付物对照（任务书）**

  | 任务书交付物 | 落点 | 现状 |
  | --- | --- | --- |
  | 可运行源代码 | `app/`、`web/`、`scripts/`、`tests/`、配置 | 未开始 / 未验收 |
  | 演示视频 ≥2min | 录屏 + `docs/DEMO_SCRIPT.md`（脚本先写） | 未开始 / 未验收 |
  | 设计文档（README）：架构图、数据流向、模块划分 | [`README.md`](../README.md)（方案版 v0.1）+ `docs/ARCHITECTURE.md`（Mermaid，待写）+ 本文档 | 方案版 README 已起草（2026-12-19）；运行类主张未验收；M5 用实测输出回填 |
  | Prompt 设计思路 | `docs/PROMPT_DESIGN.md` + `prompts/`（前后对比 + 评测数据） | 待写 / 未验收 |
  | 难点与解决方案 | `docs/CHALLENGES.md`（问题→根因→尝试→最终→教训） | 待写 / 未验收 |
  | 敏感信息管理 | `.env.example` + 配置加载器；仓库无密钥 | 未开始 |
  | AI 编程辅助工具使用 | README 如实说明所用工具 | README 已含声明口径；M5 按实际开发过程回填 |

- **README 必须包含**：项目亮点、架构图（Mermaid）、快速开始（3–4 条命令）、Demo 演示路径、模块说明（链接本文档）、评测结果（来自 EVAL_REPORT）、已知限制、AI 工具使用声明。
- **验收信号（未验收）**：全新环境按 README 可启动；`make seed/dev` 成功；仓库无密钥；Mock 模式 `make eval` 生成报告；视频覆盖输入到输出全过程。
- **里程碑**：M0（脚手架与 .env.example）、M5（文档与视频）。

---

## 3. 两条端到端主链路

### 3.1 场景一

`上传（Mod-01）→ 解析/抽取（Mod-02）→ 入库与索引（Mod-03）→ 学历硬门槛 + 11 维评分 + 证据回验 + 代码聚合 + 蓝军复核（Mod-04）→ HR 门（唯一人工门，1 道 `interrupt`，v0.1 默认）→ 覆盖清单 + RAG/面试鸭参考检索 + 生成/补题 + 校验 + 自动锁版（Mod-05）→ 场景二（Mod-06）`

### 3.2 场景二

`读取 locked QuestionSet + MatchReport + 人设 → 确定性装配 / 锁角（Mod-07）→ 独立会话（Mod-06）→ 每轮 [回答 → analyze-answer → plan-turn → validate-turn-plan（代码）→ compose-reply（唯一注入人设）→ update_state] → 结束 → 逐题评估 + 代码聚合 → 终评报告 → HR 决策（Mod-09 反馈）`

---

## 4. 五个评估维度如何闭环

| 评估维度（任务书） | 对应模块与机制 | 可验收证据 |
| --- | --- | --- |
| ① AI 工程化能力（Agent 编排 / Harness / Prompt / 幻觉与格式） | Mod-08：LangGraph StateGraph 编排 + Checkpointer/interrupt + 按角色 Profile/thread 隔离 + Skill 注册表 + 统一协议 + schema 校验 + json_repair + Prompt 版本化；Mod-02/04：证据逐字回验 + 注入防护；Mod-06：白名单动作 + 代码 validator + 追问硬上限；Mod-07：防污染四闸 | 源码、`step_runs`、单元测试、`docs/PROMPT_DESIGN.md`、`docs/EVAL_REPORT.md` |
| ② 系统完整性（闭环 / 输入输出 / 异常处理） | 两条 E2E 全链路；Mod-01 幂等 + 异步 + 回执；Mod-02 解析错误状态；Mod-04/05/06 全流程校验与 fallback；无 Key Mock 降级；刷新恢复；审计记录 | E2E 测试、异常用例测试、演示视频、截图 |
| ③ 创新与深度（反思 / 飞轮） | Mod-04 蓝军复核（≤1 次复评）；Mod-02/04 证据修复；Mod-05 定向补题 ≤2 轮；Mod-06 矛盾检测与跨轮记忆引用；Mod-09 HR 反馈检索校准 + 题质量分 + 一致率看板 + Prompt 版本对比 | 评测报告对比、校准看板截图、测试用例 |
| ④ 代码与文档质量（结构 / 易懂 / 复现成本） | 分层目录 + 类型注解 + Pydantic 契约 + 配置外置 + 关键中文注释；Mod-08 配置化；Mod-11 README + 架构图 + Prompt 设计 + 难点 + 一键脚本 / Docker Compose | 仓库结构、README 可复现演练、`.env.example` |
| ⑤ Demo 易用性与美观度 | Mod-10 Vue3 工作台：空状态/加载态/错误态/SSE 流式/证据高亮；一键 seed 演示数据；三个角色可切换；双入口（飞书/Web）；演示视频脚本 | 浏览器实测截图、录屏、E2E 走查记录 |

---

## 5. 跨模块数据契约（核心字段）

| 对象 | 关键字段 | 产生 / 消费 |
| --- | --- | --- |
| `ParsedDocument` | `doc_id, kind(jd\|resume), markdown, pages[], sha256, parser, status(parsed\|needs_ocr\|needs_password\|failed)` | Mod-02 → Mod-03 / 抽取 |
| `EvidenceSpan` | `evidence_id, doc_id, field, quote, char_start, char_end, sha256` | Mod-02/04/05/06 引用；**不可变** |
| `ResumeProfile` | `name, contact, summary, education[], experience[], projects[], skills{hard,soft}, certificates[], publications[], patents[], open_source[], years_of_experience, degree_level, source_spans` | Mod-02 → Mod-04/05/06 |
| `JobSpec` | `title, seniority, domain, must_have[], nice_to_have[], responsibilities[], soft_skills[], disqualifiers[], years_required` | Mod-02 → Mod-04/05/06（单一事实源） |
| `MatchReport` | 见 Mod-04；含 `dimensions[]`、`base_100`、`education_bonus`、`total`（可为 null）、`score_status`、`decision_suggestion`、`reflection`、`config_snapshot` | Mod-04 → Mod-05 / 06 / 09 |
| `QuestionSet` | `id, job_id, version, status(draft\|locked\|unqualified), questions[{id, question, category, why_this_candidate, assess_points[], difficulty, anchors{5,3,1}, follow_ups[], must_have_refs[], resume_refs[], evidence_refs[], source_question_id?, source_question_url?}], coverage_json, config_snapshot, hash` | Mod-05 → Mod-06（只读 locked） |
| `TurnPlan` | `{action ∈ 白名单, question_id?, rationale, target_gap?}` | `plan_turn` → `validate_turn_plan`（代码） |
| `InterviewSession` | `interview_id, application_id, persona_id/version/prompt_hash, persona_locked, status, phase, state_json, turn_count, started_at, ended_at` | Mod-06 / 07 |
| `InterviewMessage` | `id, interview_id, turn_no, role, content, analysis_json, plan_json, created_at` | Mod-06（按 interview_id 隔离） |
| `FinalReport` | `interview_id, persona_snapshot, question_scores[], dimension_scores{}, communication, strengths[], risks[], next_round_suggestions[], recommendation, evidence_refs[], unexamined_items[]` | Mod-06 → Mod-09 / HR |
| Skill 返回 | `{ok, data, error{code,message,retryable}, evidence_refs[], meta{skill_version,prompt_version,model,latency,tokens}, trace_id}` | Mod-08 所有 Skill |

---

## 6. 异常处理与降级总表

| 情况 | 处理 | 用户/系统可见信号 |
| --- | --- | --- |
| 文件类型不支持 / 超 10MB / 空文件 | 入口直接拒绝 | 回执/Toast 原因 |
| 扫描件 / 加密 PDF | `needs_ocr` / `needs_password` | 明确提示，不静默失败 |
| 重复上传 / 重复飞书事件 | 幂等键唯一约束 | 返回已有 `doc_id`，不重复处理 |
| 简历含注入指令 | 当数据处理 + 记 `injection_hits`，不改分 | 报告 flag；评测用例覆盖 |
| LLM 超时 / 5xx | 重试（带退避）→ 仍失败按运行报错，保留中间步骤 | `step_runs` + 前端错误态；**不伪装完成** |
| LLM JSON 不合法 | json_repair + 重新提示 ≤2 次 | 仍失败 → 结构化错误 |
| quote 回验未命中 | 证据修复 1 次；可选维 0 分 / 核心维 `insufficient_evidence` | 维度标「证据不足 / 待人工」 |
| 学历缺失 / 无法判定 | 转人工核实，不自动淘汰 | `needs_manual_education` |
| `degree_rank < JD.min_degree` | 代码硬门槛直接淘汰 | `rejected_hard_gate`（唯一自动淘汰例外） |
| 任一核心维证据不足 | `total=null` + 待人工核实，不自动分级 | 报告明确「证据不足」 |
| 题单校验不过 | 定向补题 ≤2 轮；仍不过 → `unqualified`，不发布 | 题单页校验提示 + HR 通知 |
| 面试非法计划（越权动作/超额追问/重复题） | validator 拒绝 + 确定性 fallback | 计划变更写 trace；评审测试覆盖 |
| 页面刷新 / SSE 断开 | 按 `turn_no` 从 SQLite 恢复会话 | 刷新不丢上下文 |
| RAG 空库 / 低分 | 无需强造引用，自研新题；记录降级 | 展示无参考/本地种子来源 |
| Milvus / MinIO 异常 | VectorStorePort / ObjectStorePort 切换本地回退适配器 | 显式降级提示，不静默 |
| 飞书未配置 / 下载失败 / 回调超时 | 未配置自动关闭；失败重试 ≤3 并回执；3 秒内先 ACK | Web 主流程不受影响 |
| HR 门驳回 | 新版本 `screen:{application_id}:v{run_version}`；`rerun_from` 默认 `match_draft`（只重跑评分）或 HR 选 `extract_profile`（重跑解析抽取）；材料问题走重新上传 | 审计 + 新草稿；并发唯一约束 + 乐观锁 |
| HR 门待定 | 图内循环 `interrupt` 挂起（`awaiting_hr`），不推进到出题/场景二；HR 通过 / 驳回 / 淘汰 / 人工核实学历均 resume 当前 thread | 不推进、不丢状态 |
| `needs_manual_education` / `rejected_hard_gate` 终态 | 不设 interrupt，落库 END；HR 点「人工核实 / 改判学历」→ 写记录与理由 → 新 `run_version` 从 `hard_filter` 重跑；旧运行只读 | 两套挂起模型操作分离 |
| 人设未注册 / 被篡改 / 中途要求换角 | 拒绝加载；锁角；换角只能新会话 | 报错 / 会话不变 |
| 无 LLM Key | 显式 Mock 模式（或提示配置 Key），真实模式不静默回退 | 顶部/报告标注 `mock` |

---

## 7. 里程碑与模块交付顺序

| 阶段 | 时间 | 交付模块 / 内容 | 验收信号（未验收为默认） |
| --- | --- | --- | --- |
| M0 规划与地基 | 12-19 上午 | Mod-08 骨架；Mod-03 D1 Spike（先起 Docker：Milvus + MinIO）；Mod-02/04/05 金标数据（3 JD × 10–15 简历）；Mod-11 `.env.example` / docker-compose / Makefile / 目录 | 计划与 fixtures 落盘；环境可用；Spike 通过或明确回退本地种子 + 哈希 64 维检索 |
| M1 场景一后端闭环 | 12-19 下午–晚 | Mod-01(Web) → Mod-02 → Mod-03 → Mod-04 → Mod-05；API；Mod-08 注册表与统一协议 | 命令/API 对 1 JD × 3 简历跑出结构画像、11 维分 + 证据、≥10 题；pytest 通过 |
| M2 场景二后端闭环 | 12-20 上午 | Mod-06 + Mod-07；会话/状态/预算/记忆；终评报告；SSE | 脚本/接口完成 ≥6 轮文字面试并产出报告；validator 拒绝非法计划 / 超额追问测试通过 |
| M3 前端 Demo | 12-20 下午–晚 | Mod-10 工作台（两场景全流程） | 浏览器实测完整走通两场景；截图/录屏素材 |
| M4 评测与飞轮 + 飞书 | 12-21 上午 | Mod-09；Mod-01(飞书 Bot + 卡片 + 幂等)；题库种子 + 面试鸭 A 适配器（时间盒 2h，超时降级） | `make eval` 产出指标；注入简历测试通过；飞书卡片发送成功或明确标注未完成 |
| M5 交付收口 | 12-21 下午–晚 | Mod-11：README / 架构图 / PROMPT_DESIGN / CHALLENGES / EVAL_REPORT / DEMO_SCRIPT / 视频 / 清洁环境复验 | 干净环境按 README 可启动；视频覆盖输入→输出；交付清单逐项勾选（实测证据） |

---

## 8. 待拍板与待提供（阻塞与不阻塞）

| 项 | 当前状态 / 本方案采用口径 | 需要你 |
| --- | --- | --- |
| Q1 场景一边界（“1 Agent + 多 Skill”怎么落） | 本方案：LangGraph 编排；场景一 = 确定性 `Scene1Graph` 调 4 个 Skill（ingest-parse / extract-profile / match-score / question-gen；kb-search 共享检索）；场景二 = 按角色 Profile 编译的 `InterviewGraph`（每场独立 thread）在锁题单内有限自选动作 | 确认此表述 |
| Q2 HR 人工门数量 | 本方案默认 **1 道**（匹配评分后、出题前：通过/待定/驳回/淘汰；驳回 → 新 `run_version`，`rerun_from` 默认 `match_draft` / 可选 `extract_profile`、待定循环 interrupt 挂起（`awaiting_hr`）、淘汰留痕终止）；可选扩展第 2 道“题单发布确认”，启用需同步更新 ADR-001 / v5 | 确认 1 道（默认）or 启用 2 道 |
| Q3 11 维权重与阈值 | 采用本方案 11 维权重 + 75/60/45 阈值（标待黄金集校准）；LLM 不自求和 | 确认或调整权重 |
| Q4 锁题单后加题 / 追问预算 | 不临时改题/加题；单题追问默认 ≤2（可配 1–2）；总轮次默认 12；缺口回场景一重出「新版本题单」 | 确认 |
| Q5 RAG 首发知识与种子题 | 只灌「已验证题库 + rubric 锚点 + JD 知识」；种子题须带 source/version/status=published 并通过同一 validator；空库降级自研题 | 确认；给题库文件（路径/格式/是否带答案与评分标准） |
| Q6 学历政策 | **已拍板 B 方案**（见 §1） | 已确认 |
| Q7 人设多角色 | **已拍板 E 方案**（见 Mod-07） | 已确认 |
| 面试鸭 | **已拍板 A 方案**（见 Mod-03/05，默认关闭） | 已确认 |
| LLM 平台与 API Key | 未提供；Mock 模式可先跑 | 提供可用平台与 Key（DeepSeek / 千问 / Kimi / OpenAI 等 OpenAI 兼容） |
| 旧飞书项目 / 流程图参考 | 本机与已知资料未定位；飞书接入按官方 Bot 事件设计 | 给链接 / 路径 / 仓库名（可选） |
| Docker / Milvus Spike 执行 | D1 第一步（≤60 分钟时间盒，不通过即显式回退本地种子题库 + 哈希 64 维检索）；本机 Docker Desktop 未启动 | 确认可执行 `docker compose up` 跑 Spike |
| 旧项目复用接口对账 | 复用飞书/知识库旧项目代码前先按 [接口对账清单](./reviews/m0-interface-reconciliation-template.md) 固定格式逐项对账（模块/来源路径 · 函数签名与 IO schema · 依赖与 Python 3.12 兼容性 · 同步/异步风格 · 外部资源 · 适配工时 vs 重写工时；适配更贵就重写）；知识库候选已定位（`course-rag` / `rag_project`），飞书源码待提供；权重预下载，演示零下载 | 对账清单填完并验证 Python 3.12 安装 |

**口径说明**：`PROJECT_PLAN.md` 的 §5.1–§5.8、§7、§11、§12 已按本方案同步（11 维 × 100 分、学历 B、证据闸门、面试鸭 A、人设 E、飞书 Bot 正式入口）；仍以 `MODULE_DESIGN.md` 与 `langgraph-architecture.html` v5 / `adr-001-langgraph.md` 为最新细节口径。Q1–Q5 尚未拍板前，按本文件的建议默认值推进。

---

## 9. 文档索引

- [PROJECT_PLAN.md](./PROJECT_PLAN.md)：项目总计划（§5.1–§5.8、§7、§11、§12 已与模块方案同步）
- [README.md](../README.md)：仓库根 README（方案版 v0.1：定位、亮点、架构图、评分体系、工程化、快速开始、里程碑、限制、参考项目、AI 工具声明）
- [adr-001-langgraph.md](./adr-001-langgraph.md)：ADR-001 编排框架选用 LangGraph（已采纳；两张 StateGraph、AsyncSqliteSaver、interrupt、角色 Profile/thread 隔离）
- [config-cache-architecture.html](./config-cache-architecture.html)：运行时配置缓存三级架构（L1 · L2 · L3）设计稿（写法参照飞书平台架构文档；未实施、未验收）
- [langgraph-architecture.html](./langgraph-architecture.html)：评审版流程图与架构图（LangGraph v5：系统总体架构、Scene1Graph / InterviewGraph 流程图、多角色与 PUA 机制、关键口径；设计稿、未验收）
- 本文档：**模块化方案设计 v1.0（当前唯一模块方案总表）**

> 状态口径：以上全部验收项均未验收；所有“目标/默认/建议稿”均需你确认或代码实测后才算定稿。
