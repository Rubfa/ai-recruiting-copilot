"""简历/JD 文件解析与提示注入检测（M0 最小可用实现）。

- 文本 / Markdown：直读；
- DOCX：python-docx 段 + 表格单元格；
- PDF：PyMuPDF 逐页抽取；加密 → needs_password，全空 → needs_ocr（扫描件）；
- 解析失败不抛给上层路径，返回 ParsedDocument(status=failed)。
- 注入检测只做"标记为数据"，不改写原文（回验基准是原文 parsed_text）。
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

from app.domain.enums import DocumentKind, ParseStatus
from app.domain.models import ParsedDocument, ParsedPage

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


def _parse_text(text: str, doc_id: str, kind: DocumentKind, parser: str) -> ParsedDocument:
    raw = text if isinstance(text, str) else ""
    sha = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    hits = detect_injection(raw)
    if not raw.strip():
        return ParsedDocument(
            doc_id=doc_id, kind=kind, markdown="", pages=[], sha256=sha,
            parser=parser, status=ParseStatus.FAILED, injection_hits=hits,
        )
    return ParsedDocument(
        doc_id=doc_id,
        kind=kind,
        markdown=raw,
        pages=[ParsedPage(page_no=1, text=raw)],
        sha256=sha,
        parser=parser,
        status=ParseStatus.PARSED,
        injection_hits=hits,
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


def _parse_pdf(path: Path) -> ParsedDocument:
    import fitz  # PyMuPDF：解析 PDF 页面与文本

    doc_id = path.stem
    with fitz.open(str(path)) as pdf:
        if pdf.needs_pass:
            return ParsedDocument(
                doc_id=doc_id, kind=DocumentKind.RESUME, markdown="", pages=[],
                sha256=hashlib.sha256(path.read_bytes()).hexdigest(), parser="pymupdf",
                status=ParseStatus.NEEDS_PASSWORD,
            )
        pages: list[ParsedPage] = []
        for idx, page in enumerate(pdf, start=1):
            txt = page.get_text("text") or ""
            pages.append(ParsedPage(page_no=idx, text=txt))
    full = "\n\n".join(p.text for p in pages)
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    if not full.strip():
        return ParsedDocument(
            doc_id=doc_id, kind=DocumentKind.RESUME, markdown="", pages=pages, sha256=sha,
            parser="pymupdf", status=ParseStatus.NEEDS_OCR, injection_hits=[],
        )
    return ParsedDocument(
        doc_id=doc_id, kind=DocumentKind.RESUME, markdown=full, pages=pages, sha256=sha,
        parser="pymupdf", status=ParseStatus.PARSED, injection_hits=detect_injection(full),
    )


def parse_file(path: str | Path, doc_id: str, kind: DocumentKind = DocumentKind.RESUME) -> ParsedDocument:
    p = Path(path)
    if not p.is_file():
        raise IngestError("FILE_NOT_FOUND", f"文件不存在: {p}")
    suffix = p.suffix.lower()
    if suffix in (".txt", ".md", ".markdown"):
        return _parse_text(_read_text_file(p), doc_id, kind, parser="text")
    if suffix == ".docx":
        try:
            text, parser = _parse_docx(p)
        except Exception as exc:  # noqa: BLE001 - 损坏文件降级为 failed
            sha = hashlib.sha256(p.read_bytes()).hexdigest()
            return ParsedDocument(
                doc_id=doc_id, kind=kind, markdown="", pages=[], sha256=sha,
                parser="python-docx", status=ParseStatus.FAILED,
            )
        doc = _parse_text(text, doc_id, kind, parser=parser)
        return doc
    if suffix == ".pdf":
        try:
            doc = _parse_pdf(p)
        except Exception:  # noqa: BLE001 - 损坏 PDF 降级为 failed
            return ParsedDocument(
                doc_id=doc_id, kind=kind, markdown="", pages=[],
                sha256=hashlib.sha256(p.read_bytes()).hexdigest(), parser="pymupdf",
                status=ParseStatus.FAILED,
            )
        return doc.model_copy(update={"doc_id": doc_id, "kind": kind})
    raise IngestError("UNSUPPORTED_FILE_TYPE", f"不支持的文件类型: {suffix or '(无后缀)'}")
