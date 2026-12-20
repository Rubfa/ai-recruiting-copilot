# S0 配置三级缓存运行时接线 — 内部签收记录（s0-cache-signoff-001）

- 日期：2026-12-20
- 签收身份：Lead-2（执行 Lead）；独立复评：evaluator-2
- 签收对象：**S0 配置运行时接线**（用户要求「三级缓存必须起、Redis 打开」）
- 候选代码基线：附注标签 `s0-cache-candidate-1` → `93f59b0`（父 `9820123`/`ee64822`，功能基线 `5523f85`）
- 独立复评：[s0-cache-review-001.md](s0-cache-review-001.md)（evaluator-2 独立门禁 + 独立真实 Redis 探针，**通过，P0=0 / P1=0 / P2=2 非阻塞**）
- Lead-2 独立证据：[s0-cache-smoke-001.md](s0-cache-smoke-001.md)（独立门禁 + 真实 Redis/API 探针）
- 签收结论：**通过（内部签收）**。S0 范围「运行时配置走三级缓存、Redis L2 真实接入并可失效/降级、`/api/health` 可观察、热路径不击穿 L3」已满足；测试与文档红线通过；两项 P2 作为已知限制跟踪，不阻塞签收。
- 不改变 M3 用户验收代码基线 `8e1d3be` / `m3-fix-accepted`；旧 tag 未动；**未 push**；8000 旧 uvicorn 进程未 kill。

## 一、交付内容（代码基线 `93f59b0`）

| 项 | 交付位置 | 说明 | 结论 |
| --- | --- | --- | --- |
| 运行时三级缓存接线 | `app/core/runtime_cache.py`、`app/api/app.py`、`app/engine/service.py`、`app/engine/interview_service.py`、`app/cli.py`、`scripts/seed_demo.py` | `ScreeningEngine` / `InterviewService` / API lifespan / CLI `demo|screen|interview` 经 `resolve_runtime_bundle` → `RuntimeConfigCache`（L1→L2 Redis→L3 SQLite）读取；`seed_demo` 经 `build_runtime_config_cache` + `sync_config` 同步并失效；空库首启自动 bootstrap 只写 `config_items`/`config_snapshots`（业务表 0 行） | 通过 |
| 热路径修复 | `app/core/runtime_cache.py` | 先 `get_bundle`（L1→L2→L3 命中回填），仅 `ConfigNotFound` 冷路径才查 L3 区分空库首启/部分缺项 fail-closed；L1/L2 命中不触 SQLite | 通过 |
| `config-sync` 失效 | `scripts/config_sync.py`、`scripts/seed_demo.py`、`app/core/runtime_cache.py` | 修改 YAML 后 sync 显式失效 5 个 key（4 个配置项 + `bundle:scene1`）；旧实例冻结旧值、新建/重启实例回源 L3 新值并回填 L2/L1 | 通过 |
| `/api/health.config_cache` | `app/api/app.py` | 恰好 5 键：`l2_backend`/`l2_status`/`last_source`/`last_key`/`degraded`；只读属性访问，不 ping Redis、不查 L3、不加载模型；不返回 URL/凭据/绝对路径 | 通过 |
| 降级与脱敏 | `app/core/runtime_cache.py` | `REDIS_URL` 未配置/不可达显式 `NullCache` + 脱敏日志；运行期 circuit-breaker 回源 L3 且 `degraded=true`；带密码 URL 不回显密码 | 通过 |
| 配置与文档 | `config/settings.yaml`、`README.md` | 说明运行时以 `REDIS_URL` 为准、接线范围、引擎构造冻结 bundle、4 处 YAML 直读限制、`seed_demo --data-dir` 口径、P2 已知限制、未验收边界 | 通过 |
| 回归测试 | `tests/test_runtime_config_wiring.py`（新增 470 行/8 项） | 首启/业务表零写入、未 sync YAML 不生效、sync 真失效、partial fail-closed、L1/L2 命中零 L3、NullCache/不可达脱敏、health、API/CLI/InterviewService hash 一致 | 通过 |

## 二、门禁与独立证据矩阵

| 规则来源 / 关注点 | 验证方式 | 实际观察结果 | 结论 |
| --- | --- | --- | --- |
| Lead-2 独立门禁 | 干净工作树；`TMP/TEMP/TMPDIR` 指仓库内目录；compileall、targeted、full、golden、check_docs、`git diff --check 5523f85 HEAD`、status | compileall rc0；targeted **70 passed 11.72s**；full **579 passed, 1 warning 166.57s**（唯一 warning 为既有 fitz FutureWarning）；golden `--strict` PASS（3 JD / 36 resumes / categories 11/11 / injections=2 / pii_hits=0 / errors=0）；check_docs PASS（6 份文档）；diff-check rc0；worktree clean | 通过 |
| evaluator-2 独立门禁 | 独立复跑上述全套（后台任务；隔离全部 LLM/Redis/MinIO/Milvus/BGE env） | full **579 passed 159.23s**；targeted **70 passed 11.30s**；golden strict PASS；check_docs PASS；diffcheck rc0；compileall rc0；工作树 clean | 通过 |
| 真实 Redis 首启与 L2 命中 | Lead-2 探针（隔离 DB1）+ evaluator-2 独立探针（隔离 DB15） | 空库首启 `source=sqlite`、`config_items=4`、`config_snapshots=1`、`jobs=0`、`screening_runs=0`；bundle key 存在、TTL 约 30 天×1.0–1.2；新实例 `source=redis` 且 hash 一致；evaluator-2 将 L3 五方法替换为抛错仍 L2 命中成功（`l3_calls=[]`） | 通过 |
| 热路径零 L3 | spy `ConfigStore.read_current_many` / L2 计数 | L1 命中 `l2_get=0 / l3_calls=[]`；新实例 L2 命中 `l2_get=1 / l2_set=0 / l3_calls=[]` 并回填 L1；启动与 resolve 期间 L3 查询=0 | 通过 |
| YAML + `config-sync` 跨实例失效 | 副本 YAML `max_retries 2→7`，sync 后新旧实例对比；未 sync 修改对照 | `changed=true`，`invalidated_keys` 恰 5 个；Redis 旧 bundle key exists=0；旧引擎仍冻结 2；新实例 `source=sqlite` 值 7、hash=sync hash；再新实例 `source=redis` 值 7；未 sync 改 YAML 不生效 | 通过 |
| 降级、fail-closed 与脱敏 | 不可达带密码 URL（127.0.0.1:6399）；独立 Redis DB 空缓存 + 3/4 配置项 | 不可达回退 NullCache，日志 `l2=disabled ...`，无密码、无 `redis://`，仍读 SQLite；partial 抛 `ConfigNotFound`（缺 `interview:default`，已有 3/4 或 1/4），不自动补写、不返回部分 bundle | 通过 |
| `/api/health` 契约 | TestClient(create_app)+MockProvider；spy 下 health 不触 L2/L3/模型 | 200；`config_cache` 恰 5 键；`{l2_backend:redis,l2_status:enabled,last_source:l1,last_key:bundle:scene1,degraded:false}`；运行期 dead client `degraded=true` 且回源 SQLite；NullCache `l2_backend=null/l2_status=disabled/degraded=true`；响应不含 `redis://`/`localhost`/绝对路径/密码 | 通过 |
| 三处 hash 一致 | API/CLI/interview 对照 | engine_hash == interview_hash == CLI demo `snapshot_hash` == `ae97bb0681bfc606704a041b203cc7f6c4eca68c58a814f563c9a47e2042477d` | 通过 |
| 文档口径与边界 | 人工核对 README S0 小节、config 注释、探针数据 | 接线范围、engine 冻结需重启、4 处 YAML 直读限制、NullCache/health、seed_demo 口径、P2 已知限制、未验收边界如实披露；未宣称全链路无边界 | 通过 |
| 已知限制 P2-1：跨业务库共享同一 Redis DB | Lead-2 DB3 复现 + evaluator-2 DB15 独立复现 | 同一 Redis DB 下 DB F partial 与 DB G 空库均命中 DB A 的 bundle（`source=redis`），绕过 partial fail-closed；CLI 未带 `--data-dir` 的默认临时库同样命中共享 L2（其自身 `config_items=0`）；README 已披露「同一 Redis DB 仅服务同一配置真源/隔离库用独立 DB index」，本次再补 CLI 临时库口径 | 非阻塞发现 |
| 已知限制 P2-2：L2 命中不续期自身 TTL | evaluator-2 L2 命中前后 TTL 对比 | L2 命中只回填 L1（180s±20% jitter），L2 TTL before==after（约 30 天不续期）；到期后回源 L3 一次再回填，不影响正确性；README 口径已明确 | 非阻塞发现 |

## 三、P2 已知限制与后续处理

1. **P2-1 L2 命名空间缺失（跨业务库共享同一 Redis DB）**：单业务库 + 单 Redis DB 的既定部署内行为正确；多库共用同一 Redis DB 时存在串库风险。当前处置：README 明确约束；后续切片为 L2 key 增加业务库身份命名空间并补跨库隔离测试（CLI 默认临时库也纳入或提供关闭 L2 选项）。
2. **P2-2 L2 命中不续期自身 30 天 TTL**：非功能缺陷，L2 到期回源 L3 一次再回填；是否改为滑动续期留后续切片决定。

## 四、未验收边界

- 真实外部 Redis 集群/哨兵/多 worker 长稳运行、并发压测、故障切换；本轮仅验证本机单实例 Redis（隔离 DB1/2/3/4/7/15）与连接失败回退。
- 旧 8000 端口 uvicorn 进程（PID 55692/63416）仍为旧代码，**未 kill**；需用户自行重启后才能看到 `config_cache` 与运行新接线。
- 真实 LLM 全链路（S0 不改变评分/LLM 调用）。
- 浏览器 E2E 重跑（本轮无前端改动，沿用既有 E2E 证据）。
- 4 处 YAML 直读限制（personas 白名单、`/api/personas` 资产、`_load_rag_cfg`、`interview_graph`/`cli` 兜底）及 CLI 默认临时库与共享 Redis DB 的边界修正未实施。
- `seed_demo --data-dir` 除配置表外还会写种子 jobs/documents 与知识库索引（文档已披露）。
- 后续 S0-面试鸭接入、证据 v2 顺序需先与用户对齐确认，本签收不包含、未开工；M4/M5 未启动。

## 五、交付与后续动作

- 签收标签：`s0-cache-accepted`（本文件与 review/smoke/README 更新所在签收提交；候选 `s0-cache-candidate-1` → `93f59b0` 未动；`m3-fix-accepted` → `bda2eaf`、`rag-bge-accepted` → `64a8960` 等旧 tag 均未动）。
- 建议用户验证：确认 `.env` 配置 `REDIS_URL=redis://localhost:6379/0`（无密码）→ 停止旧 8000 进程并在项目目录重启 uvicorn → 访问 `/api/health` 确认 `config_cache.l2_backend=redis`、`l2_status=enabled`、`degraded=false`。
- 后续优先级：先与用户对齐「S0-面试鸭/飞书三级缓存口径」与「证据 v2」的先后顺序，得到确认后再派单；未确认前不擅自开工、不 push。
