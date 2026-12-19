"""M1 切片 A：解析状态、PII 等长脱敏视图与证据回验偏移、对象存储回退。"""
from __future__ import annotations

from pathlib import Path

import pytest

from app.core.object_store import (
    LocalObjectStore,
    ObjectStoreError,
    build_object_store,
    persist_parsed_document,
)
from app.domain.enums import DocumentKind, ParseStatus
from app.services.ingest import (
    IngestError,
    detect_injection,
    parse_file,
    parse_text_document,
)
from app.services.matching import verify_evidence
from app.services.pii import build_llm_redacted_text

pytestmark = [pytest.mark.m1_contract, pytest.mark.unit]

RESUME_PII = """姓名：张三
性别：男
年龄：29岁
电话：13800138000
邮箱：zhangsan@example.com
学历：本科
专业：计算机科学与技术
工作年限：5年

技能：熟练掌握 Python、FastAPI、PostgreSQL。
"""


# --------------------------------------------------------------------------- #
# 解析器：格式 / 失败状态
# --------------------------------------------------------------------------- #
def test_parse_md_txt_docx_pdf_all_parsed(tmp_path: Path) -> None:
    md = tmp_path / "resume.md"
    md.write_bytes(RESUME_PII.encode("utf-8"))
    txt = tmp_path / "resume.txt"
    txt.write_text("姓名：李四\n学历：硕士\n技能：Python\n", encoding="utf-8", newline="\n")

    from docx import Document

    docx_path = tmp_path / "resume.docx"
    d = Document()
    d.add_paragraph("姓名：王五")
    d.add_paragraph("学历：本科")
    table = d.add_table(rows=1, cols=2)
    table.rows[0].cells[0].text = "技能"
    table.rows[0].cells[1].text = "Python"
    d.save(str(docx_path))

    import fitz

    pdf_path = tmp_path / "resume.pdf"
    pdf = fitz.open()
    page = pdf.new_page()
    page.insert_text((72, 72), "Degree: Bachelor\nSkills: Python, FastAPI\nExperience: 5 years")
    pdf.save(str(pdf_path))
    pdf.close()

    md_doc = parse_file(md, "doc-md", DocumentKind.RESUME)
    assert md_doc.status == ParseStatus.PARSED
    assert md_doc.parser == "text"
    assert md_doc.markdown == RESUME_PII
    assert md_doc.pages and md_doc.pages[0].page_no == 1
    assert md_doc.sha256 and len(md_doc.sha256) == 64
    assert detect_injection(md_doc.markdown) == []

    txt_doc = parse_file(txt, "doc-txt", DocumentKind.JD)
    assert txt_doc.status == ParseStatus.PARSED and txt_doc.kind == DocumentKind.JD
    assert "李四" in txt_doc.markdown

    docx_doc = parse_file(docx_path, "doc-docx", DocumentKind.RESUME)
    assert docx_doc.status == ParseStatus.PARSED
    assert docx_doc.parser == "python-docx"
    assert "王五" in docx_doc.markdown and "Python" in docx_doc.markdown

    pdf_doc = parse_file(pdf_path, "doc-pdf", DocumentKind.RESUME)
    assert pdf_doc.status == ParseStatus.PARSED
    assert pdf_doc.parser == "pymupdf"
    assert pdf_doc.pages and pdf_doc.pages[0].page_no == 1
    assert "Python" in pdf_doc.markdown


def test_scanned_pdf_returns_needs_ocr_with_reason(tmp_path: Path) -> None:
    import fitz

    pdf_path = tmp_path / "scan.pdf"
    pdf = fitz.open()
    pdf.new_page()  # 空白页：无文本层
    pdf.save(str(pdf_path))
    pdf.close()

    doc = parse_file(pdf_path, "scan", DocumentKind.RESUME)
    assert doc.status == ParseStatus.NEEDS_OCR
    assert doc.markdown == ""
    assert "needs_ocr" in doc.error and "扫描件" in doc.error


def test_encrypted_pdf_returns_needs_password(tmp_path: Path) -> None:
    import fitz

    pdf_path = tmp_path / "enc.pdf"
    pdf = fitz.open()
    page = pdf.new_page()
    page.insert_text((72, 72), "secret resume")
    pdf.save(
        str(pdf_path),
        encryption=fitz.PDF_ENCRYPT_AES_256,
        owner_pw="owner-pw",
        user_pw="user-pw",
    )
    pdf.close()

    doc = parse_file(pdf_path, "enc", DocumentKind.RESUME)
    assert doc.status == ParseStatus.NEEDS_PASSWORD
    assert "needs_password" in doc.error


def test_corrupt_pdf_docx_failed_with_explicit_reason(tmp_path: Path) -> None:
    bad_pdf = tmp_path / "bad.pdf"
    bad_pdf.write_bytes(b"this is not a pdf")
    d1 = parse_file(bad_pdf, "bad-pdf", DocumentKind.RESUME)
    assert d1.status == ParseStatus.FAILED
    assert "PDF 解析失败" in d1.error and d1.markdown == ""

    bad_docx = tmp_path / "bad.docx"
    bad_docx.write_bytes(b"this is not a docx")
    d2 = parse_file(bad_docx, "bad-docx", DocumentKind.RESUME)
    assert d2.status == ParseStatus.FAILED
    assert "DOCX 解析失败" in d2.error


def test_empty_unsupported_oversize_missing_files(tmp_path: Path) -> None:
    empty = tmp_path / "empty.md"
    empty.write_text("   \n\n", encoding="utf-8")
    d = parse_file(empty, "empty", DocumentKind.RESUME)
    assert d.status == ParseStatus.FAILED
    assert "为空" in d.error

    bad_ext = tmp_path / "resume.exe"
    bad_ext.write_bytes(b"MZ")
    with pytest.raises(IngestError) as ei:
        parse_file(bad_ext, "exe", DocumentKind.RESUME)
    assert ei.value.code == "UNSUPPORTED_FILE_TYPE"

    big = tmp_path / "big.md"
    big.write_text("x" * 2048, encoding="utf-8")
    with pytest.raises(IngestError) as ei2:
        parse_file(big, "big", DocumentKind.RESUME, max_bytes=1024)
    assert ei2.value.code == "FILE_TOO_LARGE"

    with pytest.raises(IngestError) as ei3:
        parse_file(tmp_path / "missing.md", "missing", DocumentKind.RESUME)
    assert ei3.value.code == "FILE_NOT_FOUND"


# --------------------------------------------------------------------------- #
# PII 脱敏视图：LLM 看不到 PII，偏移不漂移，回验仍回原文
# --------------------------------------------------------------------------- #
def test_pii_redaction_view_masks_all_kinds_and_keeps_offsets() -> None:
    doc = parse_text_document(RESUME_PII, "resume-pii", DocumentKind.RESUME)
    redacted = doc.llm_redacted_text
    # 原文 parsed_text 不被修改；脱敏视图等长
    assert doc.markdown == RESUME_PII
    assert len(redacted) == len(doc.markdown)
    assert doc.pii_spans, "应识别出 PII 区间"

    # LLM 视图不含姓名/电话/邮箱/性别值/年龄值
    for secret in ("张三", "13800138000", "zhangsan@example.com", "男", "29岁"):
        assert secret not in redacted, f"LLM 脱敏视图泄露: {secret}"

    # 每个掩码区间：原文与脱敏文本长度一致、脱敏字符为 '*'（空白除外）
    for span in doc.pii_spans:
        assert 0 <= span.start < span.end <= len(doc.markdown)
        assert redacted[span.start:span.end] != doc.markdown[span.start:span.end]
        for ch in redacted[span.start:span.end]:
            assert ch == "*" or ch.isspace()

    # 非 PII 文本偏移完全一致（技能行可逐字匹配）
    needle = "熟练掌握 Python、FastAPI、PostgreSQL。"
    pos_raw = doc.markdown.index(needle)
    pos_red = redacted.index(needle)
    assert pos_raw == pos_red

    # 结构化 PII（无标签）：裸手机号/邮箱/身份证同样被掩码
    raw = "联系方式 13912345678 / 邮箱 test.user@example.org / 证件 110101199001011234 / 技能 Python"
    r, spans = build_llm_redacted_text(raw)
    assert len(r) == len(raw)
    assert "13912345678" not in r and "test.user@example.org" not in r and "110101199001011234" not in r
    assert "Python" in r
    assert {s.kind for s in spans} == {"phone", "email", "id_card"}


def test_evidence_verify_uses_original_offsets_even_for_redacted_quote() -> None:
    doc = parse_text_document(RESUME_PII, "resume-pii", DocumentKind.RESUME)
    redacted = doc.llm_redacted_text
    parsed = doc.markdown

    # 1) LLM 从脱敏视图引用一段包含掩码的个人信息行 → 按相同 offset 回原文取 quote
    idx = redacted.index("电话：")
    end = redacted.index("\n", idx)
    redacted_quote = redacted[idx:end]
    assert "*" in redacted_quote and "13800138000" not in redacted_quote
    span = verify_evidence(parsed, redacted_quote, "resume-pii", "contact", redacted_text=redacted)
    assert span is not None
    assert (span.char_start, span.char_end) == (idx, end)
    assert span.quote == parsed[idx:end]
    assert span.quote == "电话：13800138000"
    assert span.quote in parsed and parsed[span.char_start:span.char_end] == span.quote

    # 2) LLM 引用不含 PII 的技能行 → 原文直接命中，offset 与脱敏视图一致
    needle = "熟练掌握 Python、FastAPI、PostgreSQL。"
    span2 = verify_evidence(parsed, needle, "resume-pii", "skills", redacted_text=redacted)
    assert span2 is not None
    assert span2.quote == needle
    assert span2.char_start == parsed.index(needle) == redacted.index(needle)

    # 3) 伪造 quote（脱敏视图与原文都没有）→ 未命中，fail-closed 返回 None
    assert verify_evidence(parsed, "精通量子计算与核聚变控制", "resume-pii", "skills", redacted_text=redacted) is None

    # 4) 跨字段引用：quote 属于技能行但声明为学历字段 → 回验仍命中原文（由上层语义校验拒绝）
    span3 = verify_evidence(parsed, needle, "resume-pii", "degree_level", redacted_text=redacted)
    assert span3 is not None and span3.field == "degree_level" and span3.quote == needle


# --------------------------------------------------------------------------- #
# 对象存储：本地显式回退 + 幂等 + 失败原因可见
# --------------------------------------------------------------------------- #
def test_local_object_store_put_get_idempotent_and_safe_key(tmp_path: Path) -> None:
    root = tmp_path / "objects"
    store = LocalObjectStore(root, fallback_reason="测试回退")
    o1 = store.put("parsed/doc-1.md", "内容".encode("utf-8"))
    assert o1.backend == "local" and o1.fallback is True and o1.fallback_reason == "测试回退"
    assert o1.idempotent is False
    o2 = store.put("parsed/doc-1.md", "内容".encode("utf-8"))
    assert o2.idempotent is True and o2.sha256 == o1.sha256
    assert store.get("parsed/doc-1.md").decode("utf-8") == "内容"
    assert store.exists("parsed/doc-1.md")
    assert store.delete("parsed/doc-1.md") is True
    assert store.delete("parsed/doc-1.md") is False
    with pytest.raises(ObjectStoreError) as ei:
        store.get("parsed/doc-1.md")
    assert ei.value.code == "OBJECT_NOT_FOUND"

    for bad in ("../escape.txt", "/abs/path.txt", "a//b.txt", "a/./b.txt", ""):
        with pytest.raises(ObjectStoreError) as ei2:
            store.put(bad, b"x")
        assert ei2.value.code == "INVALID_OBJECT_KEY"


def test_build_object_store_explicit_fallback_and_log(tmp_path: Path, caplog) -> None:
    with caplog.at_level("WARNING"):
        store, info = build_object_store(tmp_path / "local")
    assert isinstance(store, LocalObjectStore)
    assert info.backend == "local" and info.fallback is True
    assert info.fallback_reason
    assert any("object_store backend=local fallback=true" in r.getMessage() for r in caplog.records)

    # 配置了 MinIO 但客户端不可用（注入假 MinIO 类离线抛错，不访问真实网络/端口）→ 显式回退并给出原因
    import minio as minio_module

    class _BrokenMinio:
        def __init__(self, *args, **kwargs) -> None:
            raise ConnectionError("minio unreachable (offline fake)")

    original_minio = minio_module.Minio
    minio_module.Minio = _BrokenMinio
    try:
        store2, info2 = build_object_store(
            tmp_path / "local2",
            minio_endpoint="minio.invalid:9000",
            minio_access_key="ak",
            minio_secret_key="sk",
            minio_bucket="recruit",
        )
    finally:
        minio_module.Minio = original_minio
    assert isinstance(store2, LocalObjectStore)
    assert info2.fallback is True
    assert "MinIO" in info2.fallback_reason
    # 回退原因不得暴露凭据类环境变量名或凭据原值
    assert "MINIO_" not in info2.fallback_reason
    assert "sk" not in info2.fallback_reason.split("offline fake")[0]


def test_build_object_store_injects_bounded_minio_http_client(tmp_path: Path) -> None:
    """P0-09：MinIO 客户端必须注入有界超时/有限重试的 http_client；测试全程离线（假 MinIO 类）。"""
    import minio as minio_module

    captured: dict = {}

    class _CapturingMinio:
        def __init__(self, endpoint, access_key=None, secret_key=None, secure=False, http_client=None) -> None:
            captured["endpoint"] = endpoint
            captured["http_client"] = http_client

        def bucket_exists(self, bucket: str) -> bool:
            return True

    original_minio = minio_module.Minio
    minio_module.Minio = _CapturingMinio
    try:
        store, info = build_object_store(
            tmp_path / "minio-bounded",
            minio_endpoint="minio.invalid:9000",
            minio_access_key="ak",
            minio_secret_key="sk",
            minio_bucket="recruit",
            connect_timeout=0.5,
            read_timeout=0.7,
            max_attempts=2,
        )
    finally:
        minio_module.Minio = original_minio
    assert info.backend == "minio" and info.fallback is False
    assert store.backend == "minio"
    http = captured["http_client"]
    pool_kw = http.connection_pool_kw
    assert pool_kw["timeout"].connect_timeout == 0.5
    assert pool_kw["timeout"].read_timeout == 0.7
    assert pool_kw["retries"].total == 2
    assert pool_kw["retries"].connect == 2
    assert pool_kw["retries"].read == 2


def test_persist_parsed_document_idempotent_keys(tmp_path: Path) -> None:
    doc = parse_text_document(RESUME_PII, "doc-persist", DocumentKind.RESUME)
    store, info = build_object_store(tmp_path / "objects")
    p1 = persist_parsed_document(store, doc, raw_bytes=b"raw-original")
    assert p1.markdown_key == "parsed/doc-persist.md"
    assert p1.raw_key.startswith("raw/doc-persist/")
    assert p1.backend == "local" and p1.fallback is True
    assert p1.markdown_idempotent is False and p1.raw_idempotent is False
    assert store.get("parsed/doc-persist.md").decode("utf-8") == RESUME_PII
    assert store.get(p1.raw_key) == b"raw-original"

    p2 = persist_parsed_document(store, doc, raw_bytes=b"raw-original")
    assert p2.markdown_idempotent is True and p2.raw_idempotent is True
    assert p2.markdown_sha256 == p1.markdown_sha256
    assert p2.raw_key == p1.raw_key
    assert p1.to_dict()["fallback"] is True
