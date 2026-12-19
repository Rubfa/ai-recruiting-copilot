# M0 独立复核：环境阻塞报告（m0-review-003）

- 复核人：独立复核（应用户要求对 M0 做验收）
- 复核基线：`0cccafa`（M0-A 签收后最后提交）；工作树含 M1 未提交改动，另行说明
- 复核日期：2026-12-19
- 结论：**未验收（环境阻塞）**。M0-A 既有验收证据链完整、静态复核通过；当前机器上 uv CPython 3.12.11 的 SQLite 文件库写入失效，导致 pytest 全套与 demo 无法复跑。**该问题经对照实验证实为运行时/系统环境问题，不是 M0 代码缺陷，也不是 M1 未提交改动引入的回归。**
- 写域：仅本报告与 `data/_eval/` 下诊断脚本（已被 .gitignore 忽略）；未修改任何业务代码/测试/配置/其它文档。

---

## 1. 既有验收证据链核对（通过）

| 环节 | 基线 | 结论 |
| --- | --- | --- |
| `m0-review-001.md` | `90250a1`（278 tests） | 不通过，4 条 P0（ScreeningState 版本字段缺失、节点命名不符、repair 上限硬编码、非法 resume 后无法恢复、重复注册不报错等） |
| 修复链 | `90250a1 → 7389ad3 → 05ed5d9 → 95e1e17` | coder 修复 |
| `m0-review-002.md` | `95e1e17`（322 tests） | 33/35 通过；剩 P0-G9-3（README 覆盖率数字失实、SqliteSaver 描述漂移）、P0-G9-4（`.tmp_learn` 残留） |
| `m0-review-002-recheck.md` | `f34bcdf` | 两项关闭，**35/35 P0 通过**，建议签收 |
| 正式签收 | `b504bd9` | Lead 签收 M0-A，放开 M1 |

本次复核抽查了 review-001 所列缺陷在当前代码中的修复情况（grep/阅读源码，非仅信报告）：

- `app/engine/state.py:17-18`：`ScreeningState` 已含 `thread_id`、`parent_run_id`（F-P0-01 关闭）。
- `app/engine/graph.py:369`：`self.repair_attempts = int(getattr(deps.bundle, "repair_attempts_max", 1))`（F-P0-03 关闭，读配置默认 1）。
- `app/core/db.py:55-74`：`screening_runs` 含 `parent_run_id`、`active_run_version`；`app/engine/service.py:230` 写 `parent_run_id`（F-P0-05 关闭）。
- `pyproject.toml`：Python `>=3.12,<3.13`、pytest markers 含 `m0_contract` 累积回归标记，与裁决一致。

## 2. 本次独立实测（通过项）

以下均为本次复核亲自执行，非引用历史报告：

| 检查 | 结果 |
| --- | --- |
| `.venv` 解释器版本 | Python 3.12.11（符合锁定） |
| git 状态 | HEAD=`0cccafa`；工作树有 M1 未提交改动（见 §5） |
| 密钥扫描（sk-/AKIA/私钥） | 仅 `tests/test_redaction.py` 中测试用假密钥，无真实凭据 |
| 硬编码绝对路径扫描（app/tests/scripts） | 0 命中 |
| 危险 YAML `yaml.load(`/拼接 SQL 扫描 | 0 命中 |
| `python scripts/validate_golden.py --strict` | `PASSED (strict=True): 3 JD / 36 resumes / categories 11/11 / injections=2 / pii_hits=0 / errors=0`，exit 0 |
| `python scripts/check_docs_consistency.py` | `PASS: 6 份文档口径一致（禁止残留 0；冻结口径齐全；README 本地链接全部存在）`，exit 0 |
| `BUSINESS_SCHEMA` 建表实测（**系统 Python 3.13.16 + SQLite 3.53.1，文件库**） | **18 表全部建成，库文件 212,992 字节**——证明 M0 的 DDL 本身在健康运行时上完全正常 |

## 3. 阻塞项：uv CPython 3.12.11 的 SQLite 文件库写入失效

### 3.1 现象

- `pytest -q` 全套卡死（e2e demo 子进程不退出）；`app.cli demo --json --data-dir <新目录>` 输出 `{"ok": false, "error": "OperationalError: no such table: main.config_items"}` 后**进程不退出**（主线程滞留 `threading._shutdown`，等待 aiosqlite worker）。
- 完整 traceback 定位：异常发生在 `app/core/db.py:481` `BusinessStore.open` 的 `await conn.executescript(BUSINESS_SCHEMA)`，报错语句为 `CREATE UNIQUE INDEX ux_config_items_current ON config_items(...)`，即**建表脚本执行后 `config_items` 等所有表均未真正创建**。

### 3.2 对照实验（决定性证据）

| 实验 | 结果 |
| --- | --- |
| uv Python 3.12.11 + SQLite **内存库**，执行完整 `BUSINESS_SCHEMA` | **OK，18 表** |
| uv Python 3.12.11 + SQLite **文件库**，逐条执行 DDL | 每条 `CREATE TABLE` 均返回 OK，但 `sqlite_master` 始终为空；建索引时报 `no such table` |
| uv Python 3.12.11 + 文件库，`CREATE TABLE foo` + commit + 重开 | 表不存在；**库文件 0 字节**，残留 512 字节 `-journal` |
| uv Python 3.12.11 + 普通文本文件写入（同目录） | **正常**（18 字节写盘、读回一致） |
| uv Python 3.12.11 + 换扩展名（.db/.dat/.txt/无扩展） | 全部失败，与扩展名无关 |
| **系统 Python 3.13.16 + SQLite 3.53.1 + 文件库**，最小建表 | **正常**（表可见，文件 8,192 字节） |
| **系统 Python 3.13.16 + 文件库**，执行完整 `BUSINESS_SCHEMA` | **正常，18 表，212,992 字节** |
| 非沙箱（提权）重跑最小建表（uv Python） | 仍失败，与命令沙箱无关 |

结论：**uv 安装的 CPython 3.12.11（`C:\Users\23326\AppData\Roaming\uv\python\cpython-3.12.11-windows-x86_64-none`，SQLite 3.50.4，`_sqlite3.pyd` 位于其 `DLLs` 目录）在文件数据库上的写入完全失效**；内存库与普通文本写入正常。可能原因：该运行时的 sqlite3.dll 损坏/被劫持，或安全软件（勒索软件防护/受控文件夹访问/EDR）按进程路径（`AppData\Roaming\uv\...`）拦截数据库文件写入。需在本机进一步排查。

### 3.3 附带发现（非代码缺陷，属环境排查线索）

- uv Python 进程对 `C:\Users\23326\AppData\Local\Temp` 建目录报 `WinError 5 拒绝访问`；普通文本写入项目目录正常。与 §3.2 合并看，指向该运行时进程的文件系统写权限/过滤存在异常。

## 4. 处置建议（修复环境后需做的复核）

1. **修复运行时**（任选其一，按顺序尝试）：
   - `uv python install 3.12 --reinstall` 重装运行时，再 `uv sync --frozen`，随后用最小用例验证：`python -c "import sqlite3; c=sqlite3.connect('data/_eval/t.sqlite'); c.execute('CREATE TABLE foo(id)'); c.commit(); print(c.execute('SELECT name FROM sqlite_master').fetchall())"`，应返回 `[('foo',)]` 且文件非 0 字节；
   - 若重装无效，检查 Windows 安全中心"勒索软件防护/受控文件夹访问"与第三方杀软的拦截记录，将 uv Python 加入信任或改用非 `AppData\Roaming` 路径安装运行时；
   - **不建议**为绕过环境问题去改项目的 Python 版本锁定（3.12 是裁决口径）。
2. 环境修复后重跑复核：`pytest -o addopts="" -q`（连续两次）+ `app.cli demo --json --use-golden-sample --data-dir <全新目录>`。若结果与 `m0-review-002` 一致（322 全绿、demo exit 0），则维持 M0-A 签收结论，本报告阻塞项关闭。
3. 在环境修复前，**M1 开发联调同样会被此问题阻塞**（业务库/checkpoint 库均为 SQLite 文件库），建议优先处理。

## 5. 工作树状态提醒（非 M0 结论，供 Lead 参考）

- 当前工作树存在 M1 未提交改动：`app/providers/llm.py`、`app/services/ingest.py`、`app/core/settings.py`、`app/services/matching.py`、`app/domain/models.py`、`app/skills/scenario1.py`、`scripts/config_sync.py`、`pyproject.toml`、多份 docs，以及新增 `tests/test_llm_real_m1.py`、`tests/test_parser_m1.py`、`app/services/docparse.py`、`config/settings.example.yaml` 等。
- 仓库根有 `pytest-of-23326/`、`tmpat7f45b7/`、`tmpt_5t6y75/`、`.tmp_accept/` 等临时目录，提交前注意清理或确认已被 .gitignore 覆盖。
- 本次复核的临时诊断脚本位于 `data/_eval/diag_*.py`，基线解包位于 `data/_eval/base/`（`git archive 0cccafa`），均在 .gitignore 忽略范围内，可按需删除。

---

*本报告仅做事实记录与环境归因，不改变 M0-A 已签收状态；环境修复后的复核通过前，pytest/demo 一项标记为"未验收（环境阻塞）"，而非"不通过"。*
