# S0 配置三级缓存运行时接线 — Lead-2 独立门禁与真实 Redis 探针证据（001）

- 日期：2026-12-20
- 候选附注 tag：`s0-cache-candidate-1` → `93f59b0`（父 `9820123`、`ee64822`；基线 `5523f85`）
- 范围：配置三级缓存运行时接线（L1 进程内 → L2 Redis → L3 SQLite `config_items`/`config_snapshots`）、`config-sync` 显式失效、`/api/health` 的 `config_cache` 只读探针、热路径 L1/L2 命中零 L3 查询、后续 S0-面试鸭/证据 v2 的前置切片
- 结论口径：**候选门禁通过，待 evaluator-2 独立复评**；本文件仅记录 Lead-2 已运行证据，不替代独立复评结论

## 1. 独立门禁（干净工作树，代码即 tag `93f59b0`）

执行环境：项目 `.venv`，`TMPDIR`/`TMP`/`TEMP` 指向仓库内 gitignored 临时目录；脚本与日志存放在 `data/_lead_s0_gate/`（不入库），探针脚本在 `data/_lead_s0_probe/`（不入库）。

| 检查 | 命令/范围 | 实测结果 | 判定 |
| --- | --- | --- | --- |
| 语法编译 | `python -m compileall app scripts` | rc=0 | 通过 |
| 定向测试 | `tests/test_runtime_config_wiring.py tests/test_config_sync.py tests/test_redis_cache.py` | 70 passed，11.72s | 通过 |
| 全量测试 | `pytest -o addopts="" -q` | **579 passed, 1 warning**，166.57s（唯一 warning 为 fitz 既有 FutureWarning） | 通过 |
| 黄金集校验 | `python scripts/validate_golden.py --strict` | PASS：3 JD / 36 resumes / categories 11/11 / injections=2 / pii_hits=0 / errors=0 | 通过 |
| 文档一致性 | `python scripts/check_docs_consistency.py` | PASS：6 份文档口径一致（禁止残留 0；冻结口径齐全；README 本地链接全部存在） | 通过 |
| diff 卫生 | `git diff --check 5523f85 HEAD` | rc=0，无输出（`9820123` 已修复 EOF 空行） | 通过 |
| 工作树 | `git status --short` | 空（clean） | 通过 |

说明：全量测试启动时 HEAD 为 `9820123`，期间 `93f59b0` 仅改 README 3 行（代码/测试未变）；golden 与 check_docs 在 `93f59b0` 上执行。

## 2. 真实 Redis 探针（独立进程，隔离配置副本与临时 SQLite）

隔离 Redis DB1（`redis://localhost:6379/1`），临时库位于 `data/_lead_s0_probe/work/`（执行后清理），探针未读取用户 `.env` 中的凭据。

| 步骤 | 场景 | 实测结果 | 判定 |
| --- | --- | --- | --- |
| A | 空库首次启动 + 首启自动 bootstrap | `last_source=sqlite`，`config_items=4`，`config_snapshots=1`，`jobs=0`，`screening_runs=0`；L2 `backend=redis/status=enabled`；Redis key `recruit:cfg:v1:bundle:scene1` 存在；TTL=2956219s（约 30 天 TTL 的 1.14×）；bundle hash 前缀 `ae97bb0681bfc606` | 通过 |
| B | 新实例（新 L1 空）从 L2 命中 | `last_source=redis`，`last_key=bundle:scene1`，hash 与 A 一致 | 通过 |
| C | 修改 YAML `max_retries: 2→7` 后执行 `sync_config` | `changed=true`，`invalidated_keys=[settings:global, rubric:match_11d, questions:default, interview:default, bundle:scene1]`，Redis 旧 bundle key 存在数=0；新 cache 回源 SQLite：`source=sqlite`、`max_retries=7`、hash 变化；再新实例命中 Redis：`source=redis`、新 hash 一致、TTL=3051407s | 通过 |
| D | Redis 不可达（`127.0.0.1:6399`） | 显式回退 `NullCache`，日志脱敏为 `l2=disabled (Redis 连接失败 127.0.0.1:6399/0，显式回退 NullCache: TimeoutError)`；`source=sqlite`、`max_retries=7`，无崩溃 | 通过 |
| E | 部分缺项（独立 Redis DB4 空缓存 + 仅剩 1/4 配置项） | `ConfigNotFound: 缺少必需配置 interview:default（bundle:scene1 fail-closed；已有 1/4 项，请先执行 config-sync 补齐）`，不自动补写、不返回部分 bundle | 通过 |
| F | 未 sync 的 YAML 修改 | 仍返回 `source=redis`、`max_retries=7`（旧已同步值），YAML 直改不生效 | 通过 |

探针结束后已清理临时目录，并确认 Redis DB0/1/2/3/4/15 下 `recruit:cfg:v1:*` key 数均为 0。

## 3. 真实 Redis + API 应用层探针（`create_app` + MockProvider）

隔离 Redis DB2，临时 SQLite/对象目录位于仓库内临时目录（执行后清理）。

| 场景 | 实测结果 | 判定 |
| --- | --- | --- |
| 首启 `/api/health` 的 `config_cache` | `{l2_backend: redis, l2_status: enabled, last_source: l1, last_key: bundle:scene1, degraded: false}`；`max_retries=2`；engine/interview/cache 三处 `bundle_hash` 一致；Redis `bundle:scene1` 存在，TTL=2728402s | 通过 |
| 新实例热路径（spy `ConfigStore.read_current_many`） | 启动期间 L3 查询=0；L1 命中 resolve 后仍=0；`cache.last_source=l1`（L2 命中不触 L3） | 通过 |
| `config-sync` 后新旧实例对比 | `changed=true`、5 个 key 失效、Redis bundle 存在数=0；旧 app1 引擎仍冻结旧值 `max_retries=2`（构造期冻结）；新 app3 引擎读到 7 且 hash 等于 `sync_res.bundle_hash`；TTL=2869316s | 通过 |
| 运行期 Redis 故障 | 真实 `RedisCache` 换 dead client 抛 `ConnectionError` 后：日志 `l2=degraded backend=redis op=get key=bundle:scene1 err=ConnectionError circuit_open=30s`；resolve 回源 SQLite `max_retries=7`、`l2.degraded=True`；`/api/health` 显示 `{l2_backend: redis, l2_status: enabled, last_source: sqlite, last_key: bundle:scene1, degraded: true}` | 通过 |
| `/api/health` 脱敏 | 200 响应原文不含 `redis://`、`localhost`、绝对路径；探针记录健康检查不触发外部调用（monkeypatch L2 get/set 抛错仍返回 200） | 通过 |

## 4. 独立发现：跨业务库共享 Redis L2 的命名空间边界

- 复现：Redis DB3；DB A 首次 resolve 写入 `recruit:cfg:v1:bundle:scene1`（hash `ae97bb0681bf…`）；DB B 仅有 partial 配置项且与 A 共用同一 `REDIS_URL` 时，`resolve_runtime_bundle(db_b)` 未报错，直接返回 DB A 的 bundle（`last_source=redis`、hash 与 A 相同），绕过了 DB B 的 partial fail-closed。
- 根因：L2 key 仅含 `bundle:scene1`/`settings:global` 等逻辑 key，不含业务库路径命名空间；同一 Redis DB 被多个配置真源共用时发生串库。
- 当前处置：`93f59b0` 的 README 已明确披露「同一 Redis DB 仅应服务同一配置真源；`--data-dir` 隔离库验证须使用独立 Redis DB index（如 DB 15）或避免与生产库共用同一 `REDIS_URL`」。未在本候选扩大修改 key schema。
- 等级：Lead-2 建议按**已知限制 P2** 处理，最终由 evaluator-2 复评判定；若判 P1，应另立修复切片为 L2 key 增加业务库命名空间并补跨库隔离测试。
- 备注：探针 E（partial fail-closed）必须使用独立 Redis DB index 验证，否则会命中另一库缓存的 bundle。

## 5. 未验收边界与待办

- 8000 端口旧 uvicorn 进程（PID 55692/63416）仍在运行旧代码；**未 kill**，需用户自行重启后 `/api/health` 才会出现 `config_cache` 并加载新接线。
- 未验收：真实 Redis 集群/哨兵/多 worker 持久运行；真实 LLM 全链路（S0 修复不改变评分调用）；浏览器 E2E 重跑（本轮无前端改动）；压测长稳。
- README 已披露的边界（不宣称已实现）：引擎/服务在构造期冻结 bundle，`config-sync` 后需重启/重建实例；仍有 4 处 YAML 直读不在本次缓存接线内（`personas.py` 白名单、persona 文件、`knowledge.py` 的 RAG 配置与默认题库、`interview_graph.py` / `cli.py` 兜底），改配置后需同步重启；`seed_demo --data-dir` 除配置表外还会写种子 jobs/documents 与知识库索引。
- 本候选未 push；M3 验收基线 `8e1d3be` / `m3-fix-accepted` 未动；后续 S0-面试鸭与证据 v2 待本复评通过且用户确认后放行。
- 待 evaluator-2 产出 `docs/reviews/s0-cache-review-001.md` 后，由 Lead-2 汇总签收并决定是否进入 S0 下一阶段。
