# S0 配置三级缓存运行时接线 — 独立窄复评报告（s0-cache-review-001）

- 评审身份：`evaluator-2`（独立蓝军，独立于 coder-2 / Lead-2 门禁）
- 评审日期：2026-12-20
- 评审对象：附注标签 `s0-cache-candidate-1` 对象 `93f59b0` → commit `93f59b0d7f9c5e5b1ca7ecea87efc6b3b2fef801`（父 `9820123`/`ee64822`，基线 `5523f85`）；评审时 HEAD `cdacf8ea9e02a49a5dcec42cf299fa787ccf9c11` 仅比候选多 Lead-2 取证报告 `docs/reviews/s0-cache-smoke-001.md`（代码基线一致）；M3 基线 `8e1d3be` 未动，旧 tag 未动。
- 允许写入：仅本报告 `docs/reviews/s0-cache-review-001.md`。未修改 app/tests/README/config/scripts；未读 `.env`；未联网；未 push/打 tag/改 history；未触碰 `data/_lead_s0_gate/*`、`data/_lead_s0_probe/*`。
- 复验方式：本报告判定全部来自 `evaluator-2` 本轮独立执行（离线门禁复跑 + 独立探针 `data/_eval_s0_tmp/probe_s0_eval.py`：真实 Redis DB15、临时 SQLite、config 副本、隔离 env）。Lead-2 `s0-cache-smoke-001.md` 仅作对照。
- 结论词表：`通过` / `未通过` / `变更请求` / `非阻塞发现` / `未验收`。

## 一、结论摘要

**总体结论：`通过`（P0 = 0，P1 = 0，P2 = 2，均为非阻塞观察）。S0 范围「三级缓存必须起、Redis 打开」已满足：L1/L2/L3 运行时接线、`config-sync` 显式失效、热路径零 L3、`/api/health` 五字段只读探针、无凭据泄露均经独立复验；建议 Lead-2 签收 `s0-cache-candidate-1`。已知跨业务库共享同一 Redis DB 的命名空间边界不阻塞签收，但应按 P2 跟踪并在 README 补充 CLI 默认临时库口径。**

| 维度 | 结论 | 关键证据 |
| --- | --- | --- |
| 独立离线门禁 | `通过` | full 579 passed (159.23s)、targeted 70 passed (11.30s)、golden strict PASS、check_docs PASS、diffcheck rc0、worktree clean |
| 热路径 L1/L2 命中零 L3 | `通过` | B：L2 命中 `l3_calls=[]`（L3 五方法全替换为抛错仍成功）；L1 命中 `l2_get=0 / l3_calls=[]`；`read_current_many` 调用数=0 |
| 真实 Redis E2E（bootstrap / 失效 / 回源） | `通过` | A：空库 source=sqlite，config_items=4 / config_snapshots=1 / jobs=0 / screening_runs=0，key 存在 TTL=2803048s（1.08× 30d）；C：`changed=true`、5 key 失效、旧对象冻结 2、新 source=sqlite 值 7 且 hash=sync hash、再新实例 source=redis 值 7 |
| 降级与脱敏 | `通过` | D：不可达 URL 回退 NullCache，日志 `l2=disabled (Redis 连接失败 127.0.0.1:6399/0, ...: TimeoutError)`，不含 `supersecret`/`redis://`，仍读 SQLite 值 7；G：运行期 dead client `degraded=true` 且 health 200 |
| 部分缺项 fail-closed | `通过` | E：独立 Redis DB7 空缓存 + 仅 3/4 项 → `ConfigNotFound: 缺少必需配置 interview:default（bundle:scene1 fail-closed；已有 3/4 项，请先执行 config-sync 补齐）`，不自动补写、不返回部分 bundle |
| `/api/health` 契约 | `通过` | config_cache 恰 5 键；数据 `{l2_backend:"redis", l2_status:"enabled", last_source:"l1", last_key:"bundle:scene1", degraded:false}`；spy 下 health 期间 L2/L3 调用均为 `[]`，无 `redis://`/`localhost`/绝对路径/凭据；NullCache 与不可达均 degraded=true |
| API/CLI/Interview hash 一致 | `通过` | engine_hash == interview_hash == `ae97bb0681bfc606704a041b203cc7f6c4eca68c58a814f563c9a47e2042477d`；CLI demo JSON `snapshot_hash` 同值 |
| 已知跨库命名空间限制 | `非阻塞发现`（P2） | 独立复现：共享 Redis DB 下 DB F partial 与 DB G 空库均命中 DB A 的 bundle（source=redis，hash `25916a…296a`，max_retries=7），绕过 partial fail-closed；README 已披露同一 Redis DB 仅服务同一配置真源，但需补 CLI 默认临时库口径 |
| L2 TTL 续期口径 | `非阻塞发现`（P2） | B：L2 命中仅回填 L1（TTL 180s+jitter），L2 自身 TTL before=after=2803048s 不续期；与「回填 L1/L2+TTL」字面有差，建议口径说明或后续刷新 |

## 二、证据矩阵（evaluator-2 本轮独立执行；探针文件在 `data/_eval_s0_tmp/probe_s0_eval.py`，JSON `probe_s0_eval.json`，结束后清理）

| 规则来源 / 关注点 | 对应文件/代码区域 | 验证方法 | 实际观察结果 | 结论 |
| --- | --- | --- | --- | --- |
| 候选基线一致性 | git 对象与工作树 | `git rev-parse`、`git status --porcelain`、`git diff --check 5523f85 HEAD`、`git diff --stat 5523f85 HEAD` | 候选 tag → `93f59b0`；HEAD `cdacf8e`；`93f59b0..HEAD` 仅 `docs/reviews/s0-cache-smoke-001.md`（+65）；5523f85..HEAD 10 文件 +798/-24（README、app/api/app.py、app/cli.py、app/core/runtime_cache.py、app/engine/interview_service.py、app/engine/service.py、config/settings.yaml、smoke 文档、scripts/seed_demo.py、tests/test_runtime_config_wiring.py）；diffcheck rc0；工作树 clean | `通过` |
| 独立门禁 full | `pytest -o addopts="" -q` | 后台 job `bash-1df58e82cf4a4062`，TMP 指仓库内 `data/_eval_s0_tmp/tmp`，显式隔离所有 LLM/REDIS/MINIO/MILVUS/BGE env | `579 passed, 1 warning in 159.23s`，exit 0（唯一 warning 为既有 fitz FutureWarning） | `通过` |
| 独立门禁 targeted | `tests/test_runtime_config_wiring.py`、`tests/test_config_sync.py`、`tests/test_redis_cache.py` | 同上 `-o addopts="" -q` | `70 passed in 11.30s`，rc=0 | `通过` |
| golden / 文档一致性 / 语法 | `scripts/validate_golden.py --strict`、`scripts/check_docs_consistency.py`、`python -m compileall app scripts` | 逐项单独进程 | golden `GOLDEN VALIDATION PASSED (strict=True): 3 JD / 36 resumes / categories 11/11 / injections=2 / pii_hits=0 / errors=0`；check_docs `PASS: 6 份文档口径一致（禁止残留 0；冻结口径齐全；README 本地链接全部存在）`；compileall rc=0 | `通过` |
| A 空库首启 bootstrap | `runtime_cache.py:818-870` `resolve_runtime_bundle`；`config_store.py:563` `sync_config` | 新临时 SQLite + 独立 Redis DB15 空库；`resolve_runtime_bundle` | `source=sqlite`，`config_items=4 / config_snapshots=1 / jobs=0 / screening_runs=0`；Redis key `recruit:cfg:v1:bundle:scene1` 存在，TTL=2803048s（在 [2592000, 3110400]）；hash=`ae97bb…477d`；max_retries=2；snapshot versions 4 项均为 "1" | `通过` |
| B L2 命中不依赖 L3、回填 L1 | `runtime_cache.py:675` `get_bundle`、`:711` L3 读 | 新 `RuntimeConfigCache`（空 L1），将 ConfigStore 的 `read_current_many/get_current/list_current/get_version/list_versions` 全替换为抛错；先 L2 命中一次，再 L1 命中一次 | L2 命中：`last_source=redis`、`l2_get_calls=1`、`l2_set_calls=0`、`l3_calls=[]`、hash 一致、L1 已回填、TTL before=after=2803048s；L1 命中：`last_source=l1`、`l2_get=0`、`l2_set=0`、`l3_calls=[]` | `通过` |
| C config-sync 失效与新旧冻结 | `config_store.py:563`；`runtime_cache.py:735-750` `invalidate` | 修改 config 副本 `settings.yaml` max_retries 2→7，`sync_config(root=..., db_path=..., cache=cacheA)`；再建 cacheC/cacheD；另建 cacheE 测未 sync YAML 7→5 | `changed=true`；invalidated_keys 恰 5 个（settings:global/rubric:match_11d/questions:default/interview:default/bundle:scene1）；sync `bundle_hash=25916a9f453a783106686a15f9298dfa4a16a2530b68094d083f0707a7cb296a`；旧 bundle max_retries=2 冻结；Redis key exists=0；cacheA L1 bundle 被清；cacheC `source=sqlite` 值 7 hash=sync hash TTL=2802240；cacheD `source=redis` 值 7 hash 同；未 sync 的 cacheE 仍 source=redis 值 7 旧 hash | `通过` |
| D Redis 不可达显式降级 + 日志脱敏 | `runtime_cache.py:307-345` `build_l2_cache`、`:68` NullCache、`:94` RedisCache | `redis_url=redis://user:supersecret@127.0.0.1:6399/0` 构造 L2 与 `resolve_runtime_bundle`；新空库与已有库 A 各一次 | 返回 NullCache（`l2_backend=null / l2_status=disabled / degraded=true`）；日志含 `l2=disabled` 与脱敏 endpoint `127.0.0.1:6399/0`，不含 `supersecret` 与 `redis://`；新空库 source=sqlite bootstrap（值 5，4/1/0/0）；已有库 A source=sqlite 值 7 新 hash | `通过` |
| E partial 独立 DB fail-closed | `runtime_cache.py:850-863`；`config_store.py` | 独立 Redis DB7 空；`apply_sync(items[:-1])` 只写 3 项；`resolve_runtime_bundle` | 抛 `ConfigNotFound: 缺少必需配置 interview:default（bundle:scene1 fail-closed；已有 3/4 项，请先执行 config-sync 补齐）`；DB 仍 3 项、Redis DB7 无 `recruit:cfg:v1:*` | `通过` |
| F 跨业务库共享同一 Redis DB（已知限制独立复现） | README S0 小节；L2 key 仅 `recruit:cfg:v1:bundle:scene1` | 共享 Redis DB15：DB F partial（3 项）新 cache resolve；新空 DB G 新 cache resolve | DB F：`source=redis`，返回 DB A 的 bundle（hash `25916a…296a`、max_retries=7），自身 SQLite 仍 3 项；DB G：`source=redis` 同 hash，自身 counts 全 0（config_items=0 / config_snapshots=0 / jobs=0 / screening_runs=0） | `非阻塞发现`（P2） |
| G health 五字段 + 不触 L2/L3/模型 | `app/api/app.py:410-432` `_config_cache_meta`、`:762-779` `/api/health`、`:584-625` lifespan | 真实 Redis + `create_app(settings, provider=MockProvider(), registry=build_registry())`；首次 GET，随后用 spy 替换 L2 的 get/set/ping/delete/invalidate_prefix 与 L3 五个读方法抛错、替换 `load_bge_providers` 抛错，再 GET | 两次均 200；config_cache 恰 5 键 `{l2_backend:"redis", l2_status:"enabled", last_source:"l1", last_key:"bundle:scene1", degraded:false}`；spy 期间 L2/L3 调用均 `[]`；响应不含 `redis://`、`localhost`、绝对路径、`supersecret`；engine_hash==interview_hash==`ae97bb…477d`；Redis key 存在 TTL=2676189 | `通过` |
| G health NullCache / 运行期不可达 | 同上；`runtime_cache.py:94-230` `RedisCache` | 新库 `redis_url=None` GET health；已有库 A 启动后清 L1、把 l2 换为 dead RedisClient（指向 6399）再 resolve + GET health | NullCache：config_cache `{l2_backend:"null", l2_status:"disabled", last_source:"l1", last_key:"bundle:scene1", degraded:true}`；dead：`{l2_backend:"redis", l2_status:"enabled", last_source:"sqlite", last_key:"bundle:scene1", degraded:true}`，值 7；均无 URL/localhost/绝对路径 | `通过` |
| G CLI hash 一致与隔离库表 | `app/cli.py:123-161`；`runtime_cache.py:799-815` | 子进程 `python -m app.cli demo --json --data-dir data/_eval_s0_tmp/probe_work/cli_demo`，env 显式隔离 LLM/MINIO/MILVUS/BGE、LLM_MODE=mock、REDIS_URL 指向已预热 Redis、CONFIG_DIR=config 副本 | rc=0，JSON ok=true、mode=mock、`snapshot_hash=ae97bb…477d` 与 API 一致；registry_calls=[ingest-parse, extract-profile, match-score, blue-team-review, question-gen]；**隔离库 counts={config_items:0, config_snapshots:0, jobs:0, screening_runs:1}**（命中共享 L2 未 bootstrap 自身 L3） | `通过`（同时为 P2 证据） |
| README S0 口径 / 未夸大 | README `:472-478`、`:773`；`config/settings.yaml` cache.l2 注释 | 关键词与实读代码/探针对照 | 已写明三级缓存范围、engine 冻结 bundle 需 restart、4 处 YAML 直读限制（personas 白名单/题库配置/面试图兜底/CLI 兜底）、settings.yaml cache.l2 描述性、L2 key 无业务库命名空间、health 5 字段、seed_demo `--data-dir` 会同时写种子 jobs/documents/知识库索引、未验收边界；未称「全链路无边界」 | `通过`（CLI 默认临时库口径待补，见 P2-1） |
| 测试改动边界 | `tests/test_runtime_config_wiring.py`（新增 470 行）、其余 2 个测试文件未改 | diff 核对 | 覆盖 bootstrap、热路径零 L3、partial fail-closed、NullCache/不可达、health、hash 一致；未删除/放宽既有断言；已知测试未覆盖跨库共享场景 | `通过` |

## 三、发现清单

### P0（阻断）：无

### P1（阻断）：无

### P2（非阻塞发现）

1. **P2-1 跨业务库共享同一 Redis DB 的 L2 命名空间缺失（Lead-2 已披露，本轮独立复现）**
   - 位置：`app/core/runtime_cache.py:52`（`L2_PREFIX = "recruit:cfg:v1:"`）、`app/core/runtime_cache.py:675-715`（L2 key 仅 `bundle:scene1`/对象 key，不携带业务库身份）；CLI 入口 `app/cli.py:123-161,349-385,548-580`。
   - 复现：共享 Redis DB15；DB A 写入 `recruit:cfg:v1:bundle:scene1`（hash `25916a…296a`、max_retries=7）；DB F 仅 3/4 项 → resolve 得 `source=redis`、返回 A 的完整 bundle，绕过 partial fail-closed；DB G 为空库 → resolve 得 `source=redis`、同 hash，自身 `config_items=0 / config_snapshots=0 / screening_runs=0`。CLI `demo` 不带 `--data-dir` 时默认创建隔离临时库，同样会命中共享 L2 且自身 L3 为空（实测 `config_items=0 / screening_runs=1`）。
   - 期望 vs 实际：README 已要求「同一 Redis DB 仅服务同一配置真源；`--data-dir` 隔离库须使用独立 Redis DB index」；实际同一 Redis DB 下 L2 无法区分业务库，且 CLI 默认临时库自动落入该边界。
   - 建议：非阻塞（单业务库 + 单 Redis DB 的既定部署内正确）；后续切片将业务库身份（如 DB 路径 hash 或显式 `business_db_id`）加入 L2 key 前缀并补跨库测试；README 边界补一句 CLI `demo/screen/interview` 省略 `--data-dir` 时的临时库同样共享 Redis DB，需配套独立 DB index/或 CLI 提供关闭 L2 选项。
2. **P2-2 L2 命中不续期 L2 自身 TTL**
   - 位置：`app/core/runtime_cache.py:675-705`（`get_bundle` 的 L2 命中分支只 `l1.set(..., ttl)`，未 `l2.set`/expire）。
   - 复现：B 中 L2 命中前后 `TTL=2803048s` 不变；L1 命中 `l2_get=0`。
   - 影响：热数据 30d TTL 到期后会回源 L3 一次再回填 L2（非故障、非数据丢失）；不影响正确性。
   - 建议：口径明确「L2 命中只回填 L1（180s+jitter），不续期 L2 30d TTL」；若要求滑动续期需在后续切片加 `expire` 并补测（当前非阻塞）。

### 对「回填 L1/L2+TTL」的核验说明

- L2 命中：回填 L1（或直接命中）并设置 L1 TTL（180s±20% jitter），**不写 L2**、不触 L3、不续 L2 TTL；实现见 `runtime_cache.py:675-705`，与代码一致，实测见 B。L3 回源：回填 L1 与 L2（write TTL 30–36d），实测 A/C 的新 cache TTL 落在范围。未发现「先查 L3 再查 L2」或 L1/L2 命中穿透 SQLite 的实现路径。

## 四、未验收边界

1. 真实外部 Redis 集群/哨兵/多 worker 长稳持久运行、并发压测、故障切换（本轮只验证本机单实例 Redis DB15 与连接失败回退）。
2. 旧 8000 端口 uvicorn 进程（PID 55692/63416）仍为旧代码，需用户重启后才显示 `config_cache`；本轮未 kill/重启。
3. 真实 LLM 全链路（S0 不在范围；S0 前基线遗留未验收项不变）。
4. 浏览器 E2E 重跑（本轮无前端改动；既有 E2E 证据沿用，不重跑）。
5. 4 处 YAML 直读限制（personas 白名单、`/api/personas` 资产、题库配置 `_load_rag_cfg`、`seed_demo`/YAML 兜底）按 README 披露仍未接入运行时三级缓存，属后续切片。
6. `seed_demo --data-dir` 除配置表外还会写种子 jobs/documents 与知识库索引（文档已披露）；本轮未对真实 `data/recruit.sqlite`、`data/checkpoints.sqlite` 做变更验证。
7. 跨业务库共享同一 Redis DB 的修复（P2-1）与 L2 TTL 滑动续期（P2-2）未实现，按非阻塞跟踪。

## 五、签收建议与交账

- 候选 `s0-cache-candidate-1`（`93f59b0`）：**`通过`（P0=0，P1=0，P2=2 非阻塞）**。独立门禁 full 579 passed / targeted 70 passed / golden strict PASS / check_docs PASS / diffcheck rc0 / worktree clean；独立真实 Redis 探针 A–G 全部硬性断言通过；已知跨库命名空间限制按 P2 非阻塞跟踪（不阻塞 S0 签收，建议下一切片修复并补 README CLI 临时库口径）。
- 清理状态：本轮临时目录 `data/_eval_s0_tmp/` 已清理；Redis DB0–15 下 `recruit:cfg:v1:*` 均为 0；未触碰 `data/_lead_s0_gate/`、`data/_lead_s0_probe/`；工作树仅新增本报告（未提交）。
- 证据位置：本轮探针脚本/JSON 位于已清理的 `data/_eval_s0_tmp/`（关键数字已写入本报告）；未修改入库证据文件。
- **evaluator-2 交账**：目标 = S0 配置三级缓存候选窄复评；结果 = `通过`（P0=0 / P1=0 / P2=2 非阻塞）；未验收项已逐条列示；最终签收由 Lead-2 / 用户决定，完成后待命。
