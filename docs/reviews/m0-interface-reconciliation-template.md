# M0 旧项目复用 · 接口对账清单（固定模板）

> 用途：复用飞书 / 知识库旧项目代码前的强制对账格式。**未完成本清单、没有逐项 `复用 / 适配 / 重写` 结论，不得把旧代码直接接进主链路。**
> 引用规范：本节起对账一律使用「小节锚点 + 关键词」（如 `ADR-001 §LangGraph 工程保障`、`MODULE_DESIGN Mod-08 工程保障`），**不再引用行号**，避免文档同步后行号漂移。
> 候选来源（2026-12-19 已定位）：
> - 知识库项目本机：`D:\实战训练\_publish\course-rag`（GitHub `Rubfa/product-manual-rag`；LangGraph + Milvus 双索引 + RRF + BGE-Reranker + HyDE + MinerU PDF→Markdown 图片回填）；另有 `D:\PythonProject\rag_project`（GitHub `Rubfa/rag_project`，含 HANDOFF / knowledge）。
> - 飞书项目：本机与 GitHub 11 个仓库暂未定位到源码，待用户提供仓库名/链接或本地路径；若未找到，按设计直接实现飞书 Bot 适配层，不写“复用”。

## 1. 清单表（每个候选模块一行；空表由 coder 填写）

| 模块 / 来源路径 | 函数签名 + 输入输出 schema | 依赖与 Python 3.12 兼容性 | 同步 / 异步风格 | 外部资源 | 适配工时 vs 重写工时 | 结论（复用 / 适配 / 重写） | 证据（文件:符号 / 命令输出） |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 例：`course-rag/knowledge/processor/...` | `func(x: InputSchema) -> OutputSchema`；逐字段对照新契约，差异列在备注 | 旧依赖版本、是否支持 Python 3.12.11、`uv` 可解 | sync / async；与全链路 async（`ainvoke` / `astream`）冲突点 | 模型权重路径、Docker、系统依赖 | 适配 __ h vs 重写 __ h | 按“适配更贵就重写”裁决 | 函数原文摘录 + smoke 命令 |

## 2. 填写规则（硬约束）

1. **逐字段对账**：输入输出 schema 与新契约（`ResumeProfile` / `JobSpec` / `MatchReport` / `QuestionSet` / `InterviewState` 等）逐字段对照，差什么列什么，禁止“大概能复用”。
2. **Python 3.12 兼容性必查**：旧项目锁的旧版依赖是最大坑；记录 `requirements` / `pyproject` / `uv.lock` 版本与 Python 3.12.11 可解性，并在隔离环境实际安装验证。
3. **异步风格必查**：主链路统一 async（LangGraph `ainvoke` / `astream`、`AsyncSqliteSaver` + `aiosqlite`）；旧代码同步阻塞调用必须标出并给出迁移成本。
4. **外部资源列全**：模型权重（BGE-M3 / BGE-Reranker-Large 等）本地路径、Docker 镜像、MinerU / 系统依赖；演示前权重预下载，现场零下载。
5. **适配 vs 重写算工时**：`适配工时 ≥ 重写工时 → 重写`；不为复用而复用，更不复用出第二套真源。
6. **复用边界**：复用的是检索链路 / 解析链路 / 飞书适配等**能力**；配置三级缓存、LangGraph 图状态、证据回验、聚合、validator、业务表真源仍按本项目契约实现。
7. **证据留痕**：每行结论附来源路径+函数原文摘录+验证命令/输出；未实际跑通的标「未验收」，不得写成已复用。

## 3. 验收信号

- 每个拟复用模块都有 `复用 / 适配 / 重写` 结论 + 工时对比 + Python 3.12 安装/导入验证输出；
- 适配后的模块在 Mock 模式下跑通对应最小链路（解析 / 检索 / 出题 / 面试 / 通知至少一条），或明确回退自研实现；
- 未找到的旧项目（飞书）在清单中如实标「未定位 / 自研」，不编造复用结论。
