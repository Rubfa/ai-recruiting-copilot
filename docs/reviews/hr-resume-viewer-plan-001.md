# HR 原简历查看功能 · 设计方案、逻辑框架与评审复核标准（plan-001）

- 文档日期：2026-12-21
- 代码分支：`feature/hr-resume-viewer`（功能提交 `714083b` + 复评修订提交见 §8；已推送 origin，**未合并 main**）
- 触发来源：用户 m01436（匹配报告页只展示证据引用片段，HR 判断依据不足，希望界面能看到完整原简历）
- 结论口径：本文档只使用 `通过` / `未通过` / `变更请求` / `非阻塞发现` / `未验收` 五词；无直接证据的项一律 `未验收`。
- 冻结边界：不改变 `MatchReport` / `evidence_spans` / 评分与证据校验链路；不新增数据库表与对象存储对象；不引入新依赖；`hr_gate` 等图结构不动。

---

## 1. 背景与目标

### 1.1 问题

匹配报告页（`ReportDetailView.vue`）当前只展示每个维度/门槛的**单条证据引用**（`span.quote` 片段 + 字符区间 + 证据编号）；证据抽屉内也明确提示“页面仅展示引用片段，不加载完整简历全文”。HR 仅凭这一小段片段无法核对上下文（例如技能是否真在项目中使用、职责与时间线、经历归属），判断成本高且容易误判。

### 1.2 目标

1. HR 在匹配报告页可以查看**完整原简历**：解析后的全文（与评分/证据回验同一来源），以及上传的**原始文件**（PDF/Word/Markdown/TXT）。
2. 从任一条证据引用可以**一键跳转到全文并高亮、滚动定位**该片段，保持“证据 → 原文”的可核对链路。
3. 保持只读、最小暴露：只开放页面所需白名单字段，不暴露对象存储内部 key/路径；不改变任何业务写入路径。
4. 不破坏既有契约：新增接口是 additive；不改已有 `/api/screenings/{id}/report` 结构。

### 1.3 非目标（本期明确不做）

- 不做在线编辑/批注/简历修正；
- 不做全文搜索、关键词定位、OCR 重解析（PDF 扫版仍依赖既有解析器，不保证可解析）；
- 不做登录/权限系统（当前应用为本地同源单用户工具，无 auth 层；权限边界见 §6 风险）；
- 不把完整简历写入数据库或写入日志；
- 不改变 `evidence_spans` 的校验、评分、总分、门禁逻辑。

---

## 2. 整体逻辑框架

### 2.1 数据真源（不新增存储）

| 数据 | 来源 | 说明 |
| --- | --- | --- |
| 简历文档元信息 | `documents` 表（`app/core/db.py:160` 起） | `doc_id` / `kind` / `filename` / `sha256` / `parser` / `parse_status` / `page_count` / `markdown_ref` / `job_id` 等 |
| 完整解析文本 | 对象存储 `markdown_ref` | 即 `POST /api/resumes` 时 `persist_parsed_document` 写入的 `parsed/{doc_id}.md`；`POST /api/screenings` 读取的是同一个对象（`app/api/app.py:1056` 附近），因此**全文与评分依据同源** |
| 原始上传文件 | 对象存储 `raw/{doc_id}/{sha256}` | 上传链路 `persist_parsed_document(..., raw_bytes=raw)` 写入；key 规则与写入口一致 |
| 报告→简历的关联 | `report.resume_doc_id` | 现有 `MatchReport` 字段；前端已有该字段回显 |

不新增表、不新增对象、不做数据迁移；所有读操作走既有 `store.get_document` 与 `object_store.get/exists`。

### 2.2 分层框架

```
┌─────────────────────────────────────────────────────────────────────┐
│ 前端（web/src/views/ReportDetailView.vue）                          │
│                                                                     │
│  入口 A：报告头部「查看原简历」按钮（不强制高亮）                    │
│  入口 B：证据抽屉「查看完整原简历（定位到此处）」（带 EvidenceSpan）  │
│        │                                                             │
│        ▼                                                             │
│  openResume(span?) ──> GET /api/resumes/{doc_id}/content             │
│        │                      │                                      │
│        │  高亮计算 resolveHighlightRange(text, span)                │
│        │   1) 校验 span.char_start/char_end 为整数且 0<=start<end<=N │
│        │   2) 否则回退 span.quote 在全文中的首次出现位置              │
│        │   3) 都不满足 → 仅展示全文、不高亮                          │
│        ▼                                                             │
│  el-drawer「原简历 · 文件名」                                          │
│   ├─ 元信息行：doc_id / 解析器·状态·页数 / 「打开·下载原始文件」      │
│   ├─ 加载中 / 失败提示（role=alert）                                  │
│   └─ <pre> 全文：分段渲染，高亮段 <mark class="resume-highlight">     │
│        加载完成后 nextTick + scrollIntoView 定位到高亮片段           │
│        │                                                             │
│        └─ 「打开 / 下载原始文件」= 系统原生 GET /api/resumes/{id}/file │
│             （新标签页；PDF inline 预览，其余 attachment 下载）        │
└─────────────────────────────────────────────────────────────────────┘
                              │ 同源 /api（无 CORS）
┌─────────────────────────────────────────────────────────────────────┐
│ 后端（app/api/app.py，FastAPI，create_app 内注册）                   │
│                                                                     │
│  GET /api/resumes/{doc_id}/content   (app/api/app.py:999)           │
│    store.get_document(doc_id)                                        │
│      ├─ 不存在 / kind != resume → 404 RESUME_NOT_FOUND               │
│      ├─ markdown_ref 为空 → 422 RESUME_CONTENT_UNAVAILABLE           │
│      ├─ obj_store.get(markdown_ref).decode("utf-8")                  │
│      │    失败（ObjectStoreError/OSError/UnicodeDecodeError）         │
│      │    → 422 RESUME_CONTENT_UNAVAILABLE                           │
│      └─ raw_available = bool(sha) and obj_store.exists(raw/{id}/{sha})│
│    返回 _ok({"document": 白名单7字段, "text": 全文, "raw_available"})  │
│                                                                     │
│  GET /api/resumes/{doc_id}/file      (app/api/app.py:1029)           │
│    store.get_document(doc_id) → 不存在/非 resume → 404               │
│    obj_store.get(raw/{doc_id}/{sha}) → 失败 → 404 RESUME_FILE_NOT_FOUND│
│    suffix = filename 后缀（小写）                                     │
│    media_type = 白名单映射，未知 → application/octet-stream           │
│    disposition = inline 仅 .pdf；其余 attachment                      │
│    headers: Content-Disposition（ASCII 回退 + RFC 5987 UTF-8）、      │
│             X-Content-Type-Options: nosniff、Cache-Control: no-store  │
│    返回原始字节（Response）                                           │
│                                                                     │
│  复用既有错误信封：ApiError → {"ok": false, "error": {code,message}, │
│  "trace_id"}；成功信封由 _ok(request, data) 统一生成                  │
└─────────────────────────────────────────────────────────────────────┘
```

### 2.3 关键时序

1. 用户打开匹配报告页：`GET /api/screenings/{id}/report`（既有），拿到 `report.resume_doc_id` 与各维度 `span`（`evidence_id` / `doc_id` / `char_start` / `char_end` / `quote`）。
2. 点击「查看原简历」：以 `report.resume_doc_id` 调 `content` 接口 → 全文渲染，不高亮。
3. 点击证据抽屉「查看完整原简历（定位到此处）」：以 `span.doc_id || report.resume_doc_id` 调 `content`；若同一 `doc_id` 已加载且非加载中，**不重复请求**，仅重算高亮并滚动；若仍在加载，记入 `pendingResumeSpan`，加载完成后补应用高亮。
4. 点击「打开 / 下载原始文件」：浏览器原生导航到 `/api/resumes/{id}/file`（新标签），不经过前端 fetch，不占内存二次拷贝。
5. 所有接口均为只读：无数据库写入、无 outbox、无 step_runs、无审计副作用。

### 2.4 前端状态机（原简历抽屉）

| 状态 | 触发 | 展示 |
| --- | --- | --- |
| closed | 初始 / 关闭抽屉 | 无 |
| loading | 打开且需请求 | `正在加载原简历…`（`data-testid="resume-loading"`） |
| loaded | `content` 返回且 `seq === resumeRequestSeq` | 元信息 + 全文（高亮可选）+ 原始文件链接或“原始文件不可用，仅展示解析文本” |
| error | 请求抛错（404/422/网络）且 `seq === resumeRequestSeq` | `role="alert"` 错误文案（`resume-error`，复用 `errorMessage()` 统一映射） |

并发/竞态规则：
- `resumeRequestSeq` 递增，过期响应丢弃，避免快速连点不同 `doc_id` 时旧响应覆盖新响应；
- 相同 `doc_id` 已加载时切证据只重算高亮，不发请求；
- 不同 `doc_id` 切换时先清空旧正文和原始链接状态（避免标题/链接与正文错配）。

---

## 3. 接口契约

### 3.1 `GET /api/resumes/{doc_id}/content`（`app/api/app.py:999`）

成功 `200`：

```json
{
  "ok": true,
  "data": {
    "document": {
      "doc_id": "resume-…", "kind": "resume", "filename": "…",
      "parser": "…", "parse_status": "parsed", "page_count": 2, "sha256": "…"
    },
    "text": "解析后的完整 Markdown/纯文本",
    "raw_available": true
  },
  "trace_id": "…"
}
```

| 情形 | HTTP | code |
| --- | --- | --- |
| `doc_id` 不存在，或文档 `kind` 为 `jd` 等非 `resume` | 404 | `RESUME_NOT_FOUND` |
| `markdown_ref` 为空 | 422 | `RESUME_CONTENT_UNAVAILABLE` |
| 解析文本对象缺失/不可读/非 UTF-8 | 422 | `RESUME_CONTENT_UNAVAILABLE` |

契约断言：响应不含 `markdown_ref`、`minio_key` 等对象存储内部 key/路径；`document` 仅白名单 7 字段；原始文件缺失时仍 `200` 且 `raw_available=false`（降级为仅展示解析文本）；响应头含 `Cache-Control: no-store`（简历全文含 PII，禁止浏览器/中间缓存）。

### 3.2 `GET /api/resumes/{doc_id}/file`（`app/api/app.py:1033`）

| 情形 | HTTP | 行为 |
| --- | --- | --- |
| `doc_id` 不存在 / 非 `resume` | 404 | 统一 JSON 错误信封 `RESUME_NOT_FOUND` |
| 原始对象不存在 / 不可读 | 404 | `RESUME_FILE_NOT_FOUND` |
| `.pdf` | 200 | `application/pdf`，`Content-Disposition: inline; …` |
| `.docx` | 200 | `application/vnd.openxmlformats-officedocument.wordprocessingml.document`，`attachment` |
| `.md` / `.markdown` | 200 | `text/markdown; charset=utf-8`，`attachment` |
| `.txt` | 200 | `text/plain; charset=utf-8`，`attachment` |
| 其他后缀（历史/异常数据） | 200 | `application/octet-stream`，`attachment` |

安全响应头：`X-Content-Type-Options: nosniff`、`Cache-Control: no-store`。
文件名编码：`_content_disposition`（`app/api/app.py:73`）清洗控制字符（`ch >= " "`）与 `\ / : * ? " < > |`，截断 120 字符；ASCII 回退名把不可打印/非 ASCII/引号/反斜杠替换为 `_`；另带 `filename*=UTF-8''<percent-encoded>`（RFC 5987），防响应头注入并支持中文名正常下载。

### 3.3 向后兼容

- 未修改任何既有接口的请求/响应字段；`MatchReport` 不变（仅前端读取既有 `resume_doc_id`）；
- 新增路由位于 `/api/*` 命名空间，不影响 SPA 静态回退与 `/api/*` 404 信封规则。

---

## 4. 实现落点

| 文件 | 内容 | 行号（复核修订后工作树） |
| --- | --- | --- |
| `app/api/app.py` | 媒体类型表 `_RESUME_MEDIA_TYPES`、内联白名单 `_INLINE_RESUME_SUFFIXES`、`_content_disposition` | 62–98 |
| `app/api/app.py` | `GET /api/resumes/{doc_id}/content`（响应头 `Cache-Control: no-store`） | 1000–1031 |
| `app/api/app.py` | `GET /api/resumes/{doc_id}/file` | 1033–1057 |
| `web/src/api/types.ts` | `ResumeContentData` / `ResumeContentDocument` 类型 | — |
| `web/src/api/index.ts` | `getResumeContent()`、`resumeFileUrl()` | 77 起 |
| `web/src/views/ReportDetailView.vue` | 原简历抽屉状态 + 码点高亮分段 `codePointLength`/`resumeSegments` + `resolveHighlightRange` + `openResume` | 131–200、462–540 |
| `web/src/views/ReportDetailView.vue` | 头部「查看原简历」按钮 | 970–980 |
| `web/src/views/ReportDetailView.vue` | 证据抽屉「查看完整原简历（定位到此处）」 | 1500–1510 |
| `web/src/views/ReportDetailView.vue` | 原简历抽屉模板与样式 | 1540–1580 及样式段 |
| `tests/test_m3_resume_viewer.py` | 12 项 API 契约测试（含媒体类型/Disposition 参数化、无写入副作用、白名单键集合） | 98 / 127 / 147 / 161 / 192 / 212 / 263 / 292 |
| `README.md` | 路由表 2 行 + M3 新功能说明 + 全量计数 749 | — |
| `web/e2e/zzz-hr-resume-viewer.spec.ts` | 真实浏览器 E2E（A6/A7/A8 同文档/A10；放在既有场景之后执行，避免影响场景一空态前提） | — |

---

## 5. 安全与隐私边界

1. **只读**：两个接口都无写入路径；不调用 LLM、不触发解析、不写 outbox/step_runs。
2. **类型隔离**：只允许 `kind=resume`；JD 等文档一律 `404 RESUME_NOT_FOUND`，不能借接口读 JD 文档。
3. **不泄露内部路径**：`content` 的 `document` 是白名单字段；错误消息不回显对象存储 key、绝对路径或堆栈（走 `ApiError` → 统一信封）。
4. **存储型 XSS 防护**：非 PDF 一律 `attachment` + `nosniff`；PDF 允许 `inline` 是浏览器 PDF 查看器渲染语义；前端正文用 Vue 文本插值 + `<pre>` 渲染，不使用 `v-html`，证据片段文字不会当 HTML 执行。
5. **响应头注入防护**：文件名清洗控制字符/引号/反斜杠后分别写入 ASCII 回退与 RFC 5987 参数。
6. **缓存**：`/content` 与 `/file` 两个接口都显式返回 `Cache-Control: no-store`，简历原文不落浏览器缓存。
7. **PII**：简历原文只返回给发起请求的本地同源页面；不写日志、不写数据库、不提交仓库；测试全部使用合成文本，不含真实简历。
8. **已知边界（风险）**：应用当前无鉴权/多租户隔离，任何能访问本机端口的人都能调用接口读取 `doc_id` 对应的简历原文；这是既有本地工具的整体安全模型（与既有 `/api/screenings/{id}/report` 暴露证据片段、本地上传一致），若未来部署为多用户服务，需在 auth 层之后追加资源级权限校验（本期未做）。

---

## 6. 评审与复核标准（门禁）

### 6.1 分级定义

- **P0（阻塞）**：违反契约/安全红线、数据错配、接口不可用、既有功能回归——任一 P0 存在即 `变更请求`，不得合并/签收。
- **P1（重要）**：用户在核心路径上的明显体验缺陷、错误处理缺失、可复现的竞态/一致性问题——原则上合并前修复，否则需用户明确接受并记录。
- **P2（一般）**：文案、样式细节、可维护性建议、非核心边界——记录即可，不阻塞。

### 6.2 必查项与可验收断言

| 编号 | 检查项 | 分级 | 可验收断言 / 验证方式 |
| --- | --- | --- | --- |
| A1 | 全文接口返回解析全文与白名单元信息 | P0 | 上传合成简历 → 调 `content` → `data.text` 等于对象存储 `markdown_ref` 解码文本；`data.document` 键集合**精确等值** `{doc_id, kind, filename, parser, parse_status, page_count, sha256}`（7 键，不含 `markdown_ref`/`minio_key`/`job_id`）；`raw_available=true`；响应头 `Cache-Control: no-store`（`test_resume_content_returns_full_text_and_whitelisted_document`） |
| A2 | 原文件接口返回原始字节与安全响应头 | P0 | 调 `file` → 响应体等于上传原始字节（含 PDF `%PDF-` 魔数）；`Content-Disposition` 为 `inline`（PDF）/`attachment`（其他），含 ASCII 回退名与 RFC 5987 `filename*`；`X-Content-Type-Options: nosniff`、`Cache-Control: no-store`；`Content-Type` 与白名单映射一致（`test_resume_file_returns_raw_bytes_with_security_headers`） |
| A3 | 非简历/不存在一律 404，失败关闭 | P0 | 未知 `doc_id` → 404 `RESUME_NOT_FOUND`；`kind=jd` 文档 → 404；解析文本对象被删除 → 422 `RESUME_CONTENT_UNAVAILABLE`；原始对象被删除 → `file` 404 `RESUME_FILE_NOT_FOUND` 且 `content.raw_available=false`（`test_resume_missing_or_non_resume_returns_404_and_missing_objects_fail_closed`、`test_resume_raw_available_false_when_raw_object_missing`） |
| A4 | 响应头注入防护 | P0 | 文件名含 `\r\n`、`"`、`\`、`/`、`:`、`*`、`?`、`<`、`>`、`|`、非 ASCII 时：`Content-Disposition` 单行无 CR/LF；ASCII 回退名只含安全字符；中文经 `filename*` 正确编码（`test_content_disposition_strips_header_injection_and_control_chars`） |
| A5 | 报告→原简历链路可用 | P0 | 创建筛选 → 取报告 `resume_doc_id` → 调 `content` 返回同一简历全文（`test_match_report_resume_doc_id_can_open_original_resume`） |
| A6 | 前端入口与抽屉 | P0（真实浏览器走查后） | 打开报告页：头部有「查看原简历」；打开证据抽屉：有「查看完整原简历（定位到此处）」；点击后抽屉标题含文件名、正文为全文、`<mark>` 高亮命中该片段并滚动可见；证据抽屉文案已更新为可查看完整原简历；原文含 `<script>` 等字符按文本原样显示而非执行。**合并硬条件**：合并 main 前必须完成一次真实浏览器走查（§6.5 第 1–7 步，至少覆盖 A6/A7/A8/A10/A11），或用书面明确接受“先合并后走查”；未走查前结论记 `未验收`。 |
| A7 | 高亮定位正确性 | P1 | `char_start/char_end` 合法时严格按**码点**偏移高亮（前端用 `Array.from` 码点切分，避免 UTF-16 码元与后端 Python 码点错位；含 emoji/非 BMP 字符时不错位、不回退）；偏移越界/非整数/`start>=end` 时回退 `quote` 首次匹配（`quote` 为后端折叠空白后的回验文本、未必是原文字面，落空时只不高亮不报错，属已知可接受边界）；都不满足时不高亮、不报错；加载中再次点击证据，加载完成后仍高亮最新目标（`pendingResumeSpan`）。浏览器走查覆盖 A7。 |
| A8 | 竞态与重复请求 | P1 | 同一 `doc_id` 已加载时切换证据/从头部再次打开不重复请求且不残留高亮（`web/e2e/zzz-hr-resume-viewer.spec.ts` 真实浏览器断言 `/content` 仅 1 次）；不同 `doc_id` 快速切换时旧响应不回写（`resumeRequestSeq` 守卫，代码评审通过）、不同文档切换清空上一份文档状态——**多文档快速切换未做浏览器自动化，记未验收** |
| A9 | 非 PDF 不得内联渲染 | P0 | `.md/.txt/.docx` 响应 `Content-Disposition` 以 `attachment` 开头；仅 `.pdf` 为 `inline`；未知后缀回落 `application/octet-stream` + `attachment`；`nosniff`/`no-store` 始终存在（`test_resume_file_media_type_and_disposition_by_suffix` 参数化，覆盖 pdf/docx/txt/md/未知后缀） |
| A10 | 原始文件缺失时优雅降级 | P1 | `raw_available=false` 时前端不渲染原始文件链接，显示“原始文件不可用，仅展示解析文本”，全文仍正常展示 |
| A11 | 缺失 `resume_doc_id` 的兜底 | P2 | 报告无 `resume_doc_id` 且证据无 `doc_id` 时：头部按钮不显示；强制调用 `openResume()` 弹 warning “当前报告缺少简历文档编号…”且不发请求 |
| A12 | 无写入副作用 | P1 | 调 `content`/`file` 前后 `screening_runs`、`match_reports`、`hr_decisions`、`outbox`、`step_runs`、`documents` 行数不变（`test_resume_view_endpoints_do_not_write_business_tables` 自动化断言 + 代码评审确认路由无写调用） |
| A13 | 既有回归 | P0 | 定向 `tests/test_m3_resume_viewer.py tests/test_m1_api.py tests/test_m3_api_contract.py tests/test_m0_contract.py` 全绿；合并最新 main（`6a7e23c`）后全量 `pytest` 全绿（749 passed）；`vue-tsc --noEmit` exit 0；`vite build` 成功；全部 Playwright E2E（既有 10 条 + 新增 1 条 = 11 passed，Mock 服务 + 隔离数据目录）通过；`scripts/check_docs_consistency.py` PASS |

### 6.3 证据矩阵（本轮复评修订后已取得的证据，2026-12-21）

| 规则来源 | 对应产物/代码区域 | 验证方式 | 实际观察结果 | 结论 |
| --- | --- | --- | --- | --- |
| 用户需求 m01436 / 复评意见 m01724 | `app/api/app.py:62–1057`、`web/src/views/ReportDetailView.vue:131–200,462–540,970–980,1500–1580`、`web/src/api/{types,index}.ts` | 代码评审 + 定向测试 + typecheck + build + 浏览器 E2E | 接口与两个入口、全文/码点高亮/原件链接、`no-store` 缓存头均已实现 | 通过 |
| §6.2 A1–A5、A9、A12 | `tests/test_m3_resume_viewer.py` | 合并后全量 `pytest`（含该文件 12 项） | 该文件 12 项测试全部通过（含媒体类型/Disposition 参数化 5 组、无写入副作用计数断言、白名单 7 键精确等值） | 通过 |
| §6.2 A6、A7、A8（同文档）、A10 | `web/e2e/zzz-hr-resume-viewer.spec.ts` | 真实 Chromium + 同源 FastAPI（Mock 模式）+ 隔离数据目录全量 Playwright E2E | 新增 1 条用例与既有 10 条共 `11 passed`；覆盖证据抽屉定位高亮滚动可见、`<script>` 不执行、原始文件链接与响应头、同文档不重复请求/不残留高亮、删除原始对象后降级提示 | 通过 |
| §6.2 A8（不同 `doc_id` 快速切换）、A11 | `ReportDetailView.vue` `resumeRequestSeq`/`openResume` 警告分支 | 代码评审 | 逻辑已实现；无浏览器自动化用例覆盖跨文档竞态与缺失 `resume_doc_id` 兜底 | 未验收 |
| §6.2 A13 后端回归 | worktree（合并 main `6a7e23c` 后 merge `0c9d93f`） | `pytest -o addopts="" -q` | `749 passed, 1 warning in 204.84s`（warning 为既有 fitz `FutureWarning`） | 通过 |
| §6.2 A13 前端 | `web/` | `vue-tsc --noEmit -p tsconfig.json`；`vite build` | `exit 0`；build 成功（2.36s） | 通过 |
| §6.2 A13 文档 | `README.md`、`docs/` | `python scripts/check_docs_consistency.py` | `PASS: 6 份文档口径一致`（exit 0） | 通过 |

### 6.4 复核命令（复评方可直接重跑）

```bash
# 在分支 worktree（D:\PythonProject\AI_meeting_hr_resume_viewer）复核：worktree 无 .venv，复用主仓库解释器
..\AI_ meeting\.venv\Scripts\python.exe -m pytest -o addopts="" -q tests/test_m3_resume_viewer.py tests/test_m1_api.py tests/test_m3_api_contract.py tests/test_m0_contract.py
..\AI_ meeting\.venv\Scripts\python.exe -m pytest -o addopts="" -q
..\AI_ meeting\.venv\Scripts\python.exe scripts/check_docs_consistency.py
cd web && node .\node_modules\vue-tsc\bin\vue-tsc.js --noEmit -p tsconfig.json && node .\node_modules\vite\bin\vite.js build
# 全量 Playwright E2E（真实 Chromium + Mock 后端；需先 build 出 web/dist；worktree 无 .venv 须显式指定 M3_E2E_PYTHON）
set M3_E2E_PYTHON=D:\PythonProject\AI_ meeting\.venv\Scripts\python.exe
set PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1
set M3_E2E_RUN_ROOT=<可写目录，例如 D:\PythonProject\AI_ meeting\.tmp_eval_hr\e2e-run>
node .\node_modules\@playwright\test\cli.js test
```

复核前置条件：工作树干净（`git status --short` 无本功能之外改动）；pytest/后端需要可写的临时目录与数据目录（`TMP`/`TEMP`、`M3_E2E_RUN_ROOT` 指到可写位置；若 temp 不可用会报 `No usable temporary directory found`）；worktree 无 `.venv`，须用主仓库解释器 `..\AI_ meeting\.venv\Scripts\python.exe`；E2E 须显式设置 `M3_E2E_PYTHON`（否则 server.mjs 默认找 worktree 下的 `.venv` 会失败）；worktree 检出时 `config/personas/*/*.md` 可能因 `core.autocrlf` 变成 CRLF 导致 `PERSONA_TAMPERED` 伪失败（既有 CRLF 基线），复核前规范为 LF 或 `core.autocrlf=false` 重新检出，**不要把这些人设文件提交进分支**。

### 6.5 人工走查清单（浏览器）

1. 准备 1 份含技能/项目/教育/时间线（长度 > 2 屏）的合成简历（PDF 与 TXT/MD 各一份）上传并完成筛选；
2. 打开对应匹配报告：头部出现「查看原简历」，点击后抽屉显示完整解析文本，标题为 `原简历 · <文件名>`，元信息行显示解析器/状态/页数；
3. 打开任一维度或门槛的证据抽屉：文案提示可查看完整原简历；点击「查看完整原简历（定位到此处）」→ 抽屉打开、`<mark>` 高亮并滚动到可见区域；关闭后再从另一条证据进入，高亮切换正确；
4. 点击「打开 / 下载原始文件」：PDF 在新标签内联预览；TXT/MD 触发下载且文件名正确（含中文文件名）；
5. 故意删除对象存储中的原始文件后刷新：抽屉提示“原始文件不可用，仅展示解析文本”，全文仍展示；
6. 检查浏览器 DevTools：`content` 响应不含对象存储 key；正文中若含 `<script>alert(1)</script>` 以纯文本显示，无弹窗；
7. 快速连续点击不同报告（不同 `doc_id`）：抽屉内容与标题不串档。

---

## 7. 未验收项与已知限制

| 项 | 状态 | 说明/补验路径 |
| --- | --- | --- |
| 浏览器真实 E2E（A6、A7、A8 同文档、A10） | 通过（Mock 后端 + 隔离数据目录） | 真实 Chromium Playwright `web/e2e/zzz-hr-resume-viewer.spec.ts` 自动化走查已跑通（全量 11 passed）；真实 `.env` 服务 / 真实候选人简历的浏览器验收仍为**未验收** |
| A8 跨文档快速切换竞态、A11 缺失 `resume_doc_id` 兜底 | 未验收 | 仅代码评审；如需可在后续补浏览器用例（mock report 响应） |
| 真实 PDF 大文件/超长简历（>20MB 不适用；1–5MB 多页）渲染性能 | 未验收 | 解析全文为纯文本渲染，风险低；需真实文件抽查 |
| 扫描版 PDF（无文本层）全文为空/极少 | 非阻塞发现 | 既有解析器限制；抽屉将展示解析出的少量文本，需产品口径确认是否提示“解析文本较少” |
| `content`/`file` 接口鉴权 | 未验收（既有架构限制） | 本地无 auth；若部署多用户需在网关/auth 层补资源级授权 |
| PDF 新标签内联预览、中文文件名下载在真实浏览器中的交互 | 未验收 | 响应头与链接 href 已由 API/浏览器断言覆盖；真实点击下载/PDF 内联渲染未自动化 |
| 合并最新 main | 通过 | 已合并 `6a7e23c`（含 `0fe7896`）→ merge `0c9d93f`；合并后全量 749 passed、E2E 11 passed、文档检查 PASS |

---

## 8. 变更记录与流程

- 2026-12-21：实现并提交 `714083b`（基于 `a24921a`）；按用户 2026-12-21 新增规则走独立分支，**未合并 main、未打 tag**；
- 2026-12-21：按独立复评意见完成返修并提交 `6f6abff`（`/content` 显式 `Cache-Control: no-store`、前端码点高亮、A1 精确 7 键集合、A9 媒体类型/Disposition 参数化测试、A12 无写入副作用断言、真实浏览器 E2E `zzz-hr-resume-viewer.spec.ts`、复评文档更新）；随后合并最新 main `6a7e23c`（含 `0fe7896`）得 merge 提交 `0c9d93f`，解决 README 计数冲突（合并后 749 passed）；
- 合并后门禁复跑：全量 `749 passed, 1 warning in 204.84s`；Playwright E2E `11 passed`（既有 10 + 新增 1）；`vue-tsc --noEmit` exit 0；`vite build` 成功；`scripts/check_docs_consistency.py` PASS；
- 本文件：`docs/reviews/hr-resume-viewer-plan-001.md`（随分支提交，待用户确认后与功能一起合并）。
