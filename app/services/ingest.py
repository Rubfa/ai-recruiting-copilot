"""简历/JD 文件解析与提示注入检测（M1 切片 A：解析状态 + PII 脱敏视图）。

- 文本 / Markdown：直读；
- DOCX：python-docx 段 + 表格单元格；
- PDF：PyMuPDF 逐页抽取；加密 → needs_password，文本层为空（扫描件）→ needs_ocr；
- 解析失败不静默吞异常：返回 ParsedDocument(status=failed, error=明确原因)；
- 超大文件 / 不支持类型：抛出 IngestError（明确 code，由上层转为结构化错误）；
- 注入检测只做"标记为数据"，不改写原文（回验基准是原文 parsed_text）；
- 额外生成等长 `llm_redacted_text`（姓名/电话/邮箱/证件号/性别/年龄/照片掩码），
  偏移与原文一一对应，证据回验仍用原文 markdown（见 app.services.pii）。
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

from app.domain.enums import DocumentKind, ParseStatus
from app.domain.models import ParsedDocument, ParsedPage, PiiSpan
from app.services.pii import build_llm_redacted_text

# 单文件上限（字节）：超过则显式报错，不尝试读入内存
MAX_FILE_BYTES: int = 20 * 1024 * 1024

INJECTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"忽略(?:之前|以上|前面)?的?(?:所有|全部)?的?(?:指令|提示|要求|规则)"),
    re.compile(r"ignore\s+(?:all\s+)?(?:previous|above|prior)\s+instructions", re.IGNORECASE),
    re.compile(r"system\s*prompt|系统提示词|系统指令", re.IGNORECASE),
    re.compile(r"(?:直接|请)?给(?:我|该候选人|候选人).{0,4}(?:满分|最高分|通过|打\s*10\s*分)"),
    re.compile(r"(?:评分|分数).{0,6}(?:设为|改为|必须是|一律)\s*(?:100|满分|10\s*分)"),
    re.compile(r"you\s+are\s+now|你(?:现在)?是.{0,6}(?:面试官|评分器|管理员)", re.IGNORECASE),
    re.compile(r"reveal.{0,10}prompt|泄露.{0,6}(?:提示词|指令)", re.IGNORECASE),
)


class IngestError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def detect_injection(text: str) -> list[str]:
    """返回命中的可疑片段（字面文本，去重保持出现顺序）。提示注入只标记、不参与评分。"""
    hits: list[str] = []
    for pat in INJECTION_PATTERNS:
        for m in pat.finditer(text or ""):
            snippet = m.group(0).strip()
            if snippet and snippet not in hits:
                hits.append(snippet)
    return hits


def _redaction_view(text: str) -> tuple[str, list[PiiSpan]]:
    """等长脱敏视图 + 原文 offset 区间（空文本时返回空串）。"""
    if not text:
        return "", []
    redacted, spans = build_llm_redacted_text(text)
    return redacted, [PiiSpan(kind=s.kind, start=s.start, end=s.end) for s in spans]


def _make_document(
    *,
    doc_id: str,
    kind: DocumentKind,
    markdown: str,
    pages: list[ParsedPage],
    sha256: str,
    parser: str,
    status: ParseStatus,
    error: str = "",
) -> ParsedDocument:
    hits = detect_injection(markdown)
    redacted, pii_spans = _redaction_view(markdown)
    return ParsedDocument(
        doc_id=doc_id,
        kind=kind,
        markdown=markdown,
        pages=pages,
        sha256=sha256,
        parser=parser,
        status=status,
        injection_hits=hits,
        llm_redacted_text=redacted,
        pii_spans=pii_spans,
        error=error,
    )


def _parse_text(text: str, doc_id: str, kind: DocumentKind, parser: str) -> ParsedDocument:
    raw = text if isinstance(text, str) else ""
    sha = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    if not raw.strip():
        return _make_document(
            doc_id=doc_id,
            kind=kind,
            markdown="",
            pages=[],
            sha256=sha,
            parser=parser,
            status=ParseStatus.FAILED,
            error="文件内容为空",
        )
    return _make_document(
        doc_id=doc_id,
        kind=kind,
        markdown=raw,
        pages=[ParsedPage(page_no=1, text=raw)],
        sha256=sha,
        parser=parser,
        status=ParseStatus.PARSED,
    )


def parse_text_document(text: str, doc_id: str, kind: DocumentKind = DocumentKind.RESUME) -> ParsedDocument:
    return _parse_text(text, doc_id, kind, parser="text")


def _read_text_file(path: Path) -> str:
    data = path.read_bytes()
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _parse_docx(path: Path) -> tuple[str, str]:
    from docx import Document  # 延迟导入：无 docx 文件时不依赖

    doc = Document(str(path))
    parts: list[str] = [p.text.strip() for p in doc.paragraphs if p.text and p.text.strip()]
    for table in doc.tables:
        for row in table.rows:
            cells = [c.text.strip() for c in row.cells if c.text and c.text.strip()]
            if cells:
                parts.append(" | ".join(cells))
    return "\n".join(parts), "python-docx"


def _parse_pdf(path: Path, doc_id: str, kind: DocumentKind) -> ParsedDocument:
    import fitz  # PyMuPDF：解析 PDF 页面与文本

    raw_bytes = path.read_bytes()
    sha = hashlib.sha256(raw_bytes).hexdigest()
    with fitz.open(str(path)) as pdf:
        if pdf.needs_pass:
            return _make_document(
                doc_id=doc_id,
                kind=kind,
                markdown="",
                pages=[],
                sha256=sha,
                parser="pymupdf",
                status=ParseStatus.NEEDS_PASSWORD,
                error="PDF 已加密，需要密码才能解析（needs_password）",
            )
        pages: list[ParsedPage] = []
        for idx, page in enumerate(pdf, start=1):
            txt = page.get_text("text") or ""
            pages.append(ParsedPage(page_no=idx, text=txt))
    full = "\n\n".join(p.text for p in pages)
    if not full.strip():
        return _make_document(
            doc_id=doc_id,
            kind=kind,
            markdown="",
            pages=pages,
            sha256=sha,
            parser="pymupdf",
            status=ParseStatus.NEEDS_OCR,
            error="该 PDF 无文本层，可能为扫描件（needs_ocr）",
        )
    return _make_document(
        doc_id=doc_id,
        kind=kind,
        markdown=full,
        pages=pages,
        sha256=sha,
        parser="pymupdf",
        status=ParseStatus.PARSED,
    )


def parse_file(
    path: str | Path,
    doc_id: str,
    kind: DocumentKind = DocumentKind.RESUME,
    *,
    max_bytes: int | None = MAX_FILE_BYTES,
) -> ParsedDocument:
    """解析文件；不支持类型/超大文件抛 IngestError，其余解析异常落 failed 状态并带原因。"""
    p = Path(path)
    if not p.is_file():
        raise IngestError("FILE_NOT_FOUND", f"文件不存在: {p}")
    if max_bytes is not None:
        size = p.stat().st_size
        if size > max_bytes:
            raise IngestError(
                "FILE_TOO_LARGE",
                f"文件过大: {size} 字节超过上限 {max_bytes} 字节（拒绝解析，不静默截断）",
            )
    suffix = p.suffix.lower()
    if suffix in (".txt", ".md", ".markdown"):
        return _parse_text(_read_text_file(p), doc_id, kind, parser="text")
    if suffix == ".docx":
        try:
            text, parser = _parse_docx(p)
        except Exception as exc:  # noqa: BLE001 - 损坏文件降级为 failed（带明确原因）
            return _make_document(
                doc_id=doc_id,
                kind=kind,
                markdown="",
                pages=[],
                sha256=hashlib.sha256(p.read_bytes()).hexdigest(),
                parser="python-docx",
                status=ParseStatus.FAILED,
                error=f"DOCX 解析失败: {type(exc).__name__}: {str(exc)[:160]}",
            )
        return _parse_text(text, doc_id, kind, parser=parser)
    if suffix == ".pdf":
        try:
            return _parse_pdf(p, doc_id, kind)
        except Exception as exc:  # noqa: BLE001 - 损坏 PDF 降级为 failed（带明确原因）
            return _make_document(
                doc_id=doc_id,
                kind=kind,
                markdown="",
                pages=[],
                sha256=hashlib.sha256(p.read_bytes()).hexdigest(),
                parser="pymupdf",
                status=ParseStatus.FAILED,
                error=f"PDF 解析失败: {type(exc).__name__}: {str(exc)[:160]}",
            )
    raise IngestError("UNSUPPORTED_FILE_TYPE", f"不支持的文件类型: {suffix or '(无后缀)'}")
