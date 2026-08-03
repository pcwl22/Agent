"""Parser and upload validation regression tests."""
from __future__ import annotations

import asyncio
from io import BytesIO
import subprocess
import zipfile

import docx
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import dependencies
from app.config import settings
from app.parser import ContractLimitError, extract_text_from_bytes, split_clauses
import app.parser as parser
from app.upload_utils import ALLOWED_EXT, read_contract_upload


def test_txt_decodes_utf8_bom_and_gb18030():
    utf8_text = "第一条 服务内容。"
    gb_text = "第二条 付款方式。"

    assert extract_text_from_bytes(utf8_text.encode("utf-8-sig"), "a.txt") == utf8_text
    assert extract_text_from_bytes(gb_text.encode("gb18030"), "b.txt") == gb_text


@pytest.mark.parametrize("encoding", ["utf-16", "utf-16-be"])
def test_txt_decodes_utf16_bom(encoding):
    text = "第一条 UTF-16 合同内容。"
    payload = text.encode(encoding)
    if encoding == "utf-16-be":
        payload = b"\xfe\xff" + payload

    assert extract_text_from_bytes(payload, "utf16.txt") == text


def test_parser_rejects_control_character_heavy_text_without_upload_layer():
    with pytest.raises(Exception, match="文本|编码|二进制"):
        extract_text_from_bytes(b"contract\x01\x02\x03\x04\x05text", "control.txt")


@pytest.mark.parametrize(
    "payload",
    [
        b"contract\x00text",
        b"contract\x01text",
        "contract\ufffdtext".encode("utf-8"),
        "contract\u0085text".encode("utf-8"),
    ],
)
def test_parser_rejects_even_one_binary_or_replacement_character(payload):
    with pytest.raises(Exception, match="文本|编码|二进制"):
        extract_text_from_bytes(payload, "single-control.txt")


def test_split_clauses_recognizes_number_without_following_space():
    text = "1.付款方式\n收到发票后30日内付款。\n2.交付方式\n线上交付。"

    clauses = split_clauses(text)

    assert [clause.heading for clause in clauses] == ["1.付款方式", "2.交付方式"]
    assert all(text[clause.char_start:clause.char_end] == clause.text for clause in clauses)


def test_split_clauses_keeps_numbered_subitems_inside_primary_clause():
    # 「第X条」结构存在时子编号不再拆平:标题与正文不分家,
    # 子项保留父语境(邻近窗口可跨子项),修复此前被切成 4 个顶层条款的问题
    text = (
        "第五条 交付与验收\n"
        "1. 乙方应按附件清单交付。\n"
        "2. 甲方应在验收合格后90日内支付合同价款。\n"
        "第六条 违约责任\n"
        "任何一方违约应赔偿损失。"
    )

    clauses = split_clauses(text)

    assert len(clauses) == 2
    assert clauses[0].heading == "第五条 交付与验收"
    assert "90日内支付" in clauses[0].text
    assert clauses[1].heading == "第六条 违约责任"
    assert all(text[c.char_start:c.char_end] == c.text for c in clauses)


def test_split_clauses_does_not_treat_decimal_as_numbering():
    # 「1.5万元」的 1. 不是编号,不应在此产生条款边界
    text = "合同定金说明\n1.5万元的定金应在签约后支付。\n合同其他约定\n双方另行协商。"

    clauses = split_clauses(text)

    assert all(not clause.text.startswith("5万元") for clause in clauses)
    assert any("1.5万元的定金" in clause.text for clause in clauses)


def test_split_clauses_caps_unstructured_giant_paragraph():
    # 无编号合同兜底切分要有长度上限,否则整份合同成单一巨型条款
    sentence = "双方确认本条款项下义务应当依约履行并妥善保存相关凭证。"
    text = sentence * 120  # 约 3200 字,无换行无编号

    clauses = split_clauses(text)

    assert len(clauses) >= 2
    assert all(len(clause.text) <= 1500 for clause in clauses)
    assert all(text[c.char_start:c.char_end] == c.text for c in clauses)
    assert "".join(c.text for c in clauses) == text


def test_split_clauses_hard_caps_sentence_without_punctuation():
    text = "甲" * 5000

    clauses = split_clauses(text)

    assert len(clauses) == 4
    assert all(len(clause.text) <= 1500 for clause in clauses)
    assert "".join(clause.text for clause in clauses) == text
    assert all(text[c.char_start:c.char_end] == c.text for c in clauses)


def test_split_clauses_hard_caps_numbered_primary_clauses():
    text = (
        "第一条 服务内容\n"
        + "甲" * 4000
        + "\n第二条 付款安排\n"
        + "乙" * 4000
    )

    clauses = split_clauses(text)

    assert len(clauses) >= 6
    assert all(len(clause.text) <= 1500 for clause in clauses)
    assert all(text[c.char_start:c.char_end] == c.text for c in clauses)


def test_docx_extracts_tables_headers_and_footers():
    document = docx.Document()
    document.sections[0].header.paragraphs[0].text = "合同页眉"
    document.add_paragraph("合同正文")
    table = document.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "付款期限"
    table.cell(0, 1).text = "30日"
    document.sections[0].footer.paragraphs[0].text = "合同页脚"
    buffer = BytesIO()
    document.save(buffer)

    text = extract_text_from_bytes(buffer.getvalue(), "contract.docx")

    assert "合同正文" in text
    assert "付款期限\t30日" in text
    assert "合同页眉" in text
    assert "合同页脚" in text


def test_legacy_doc_upload_is_not_advertised_as_supported():
    assert ".doc" not in ALLOWED_EXT


class _RecordingUpload:
    filename = "contract.txt"

    def __init__(self, data: bytes) -> None:
        self._data = data
        self._offset = 0
        self.read_sizes: list[int] = []

    async def read(self, size: int = -1) -> bytes:
        self.read_sizes.append(size)
        if size < 0:
            size = len(self._data) - self._offset
        chunk = self._data[self._offset : self._offset + size]
        self._offset += len(chunk)
        return chunk


def test_upload_reads_in_bounded_chunks_and_stops_at_limit(monkeypatch):
    monkeypatch.setattr(settings, "max_upload_mb", 1)
    upload = _RecordingUpload(b"x" * (2 * 1024 * 1024))

    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(read_contract_upload(upload))

    assert exc_info.value.status_code == 413
    assert upload.read_sizes
    assert all(0 < size <= 1024 * 1024 for size in upload.read_sizes)


def test_text_extraction_rejects_character_budget_overflow(monkeypatch):
    monkeypatch.setattr(settings, "max_extracted_chars", 10)

    with pytest.raises(ContractLimitError, match="字符"):
        extract_text_from_bytes(("甲" * 11).encode("utf-8"), "contract.txt")


def test_clause_split_rejects_clause_budget_overflow(monkeypatch):
    monkeypatch.setattr(settings, "max_contract_clauses", 2)
    text = "第一条 A\n内容\n第二条 B\n内容\n第三条 C\n内容"

    with pytest.raises(ContractLimitError, match="条款"):
        split_clauses(text)


def test_docx_rejects_excessive_compression_ratio(monkeypatch):
    monkeypatch.setattr(settings, "max_docx_compression_ratio", 2.0)
    payload = BytesIO()
    with zipfile.ZipFile(payload, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", "x" * 1000)
        archive.writestr("word/document.xml", "x" * 10000)

    upload = _RecordingUpload(payload.getvalue())
    upload.filename = "contract.docx"
    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(read_contract_upload(upload))

    assert exc_info.value.status_code == 413


def test_parser_rejects_excessive_docx_compression_ratio_without_upload_layer(monkeypatch):
    monkeypatch.setattr(settings, "max_docx_compression_ratio", 2.0)
    payload = BytesIO()
    with zipfile.ZipFile(payload, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", "x" * 1000)
        archive.writestr("word/document.xml", "x" * 10000)

    with pytest.raises(ContractLimitError, match="压缩比"):
        extract_text_from_bytes(payload.getvalue(), "contract.docx")


@pytest.mark.parametrize(
    ("filename", "payload"),
    [
        ("fake.pdf", b"not-a-pdf"),
        ("fake.docx", b"PK-not-a-valid-archive"),
        ("binary.txt", b"plain\x00binary"),
    ],
)
def test_upload_rejects_content_that_does_not_match_extension(filename, payload):
    import app.api as api

    response = TestClient(api.app).post(
        "/review",
        files={"file": (filename, payload, "application/octet-stream")},
    )

    assert response.status_code == 400


def test_review_rejects_structurally_deceptive_docx_as_bad_request():
    import app.api as api

    payload = BytesIO()
    with zipfile.ZipFile(payload, "w") as archive:
        archive.writestr("[Content_Types].xml", "not xml")
        archive.writestr("word/document.xml", "not xml")

    response = TestClient(api.app).post(
        "/review",
        files={
            "file": (
                "deceptive.docx",
                payload.getvalue(),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
    )

    assert response.status_code == 400
    assert "无法解析" in response.text


def test_review_rejects_truncated_pdf_as_bad_request():
    import app.api as api

    response = TestClient(api.app).post(
        "/review",
        files={"file": ("truncated.pdf", b"%PDF-1.7\ntruncated", "application/pdf")},
    )

    assert response.status_code == 400
    assert "无法解析" in response.text


def test_pdf_parser_times_out_instead_of_blocking_host_process(monkeypatch):
    def timeout(*_args, **_kwargs):
        raise subprocess.TimeoutExpired(cmd="pdf-worker", timeout=1)

    monkeypatch.setattr(parser.subprocess, "run", timeout)

    with pytest.raises(ContractLimitError, match="PDF 解析超时"):
        extract_text_from_bytes(b"%PDF-1.7\n", "timeout.pdf")


def test_pdf_worker_resource_limit_is_reported_as_contract_limit(monkeypatch):
    monkeypatch.setattr(
        parser.subprocess,
        "run",
        lambda *_args, **_kwargs: type("Result", (), {"returncode": 2, "stdout": b""})(),
    )

    with pytest.raises(ContractLimitError, match="PDF 解析超出资源限制"):
        extract_text_from_bytes(b"%PDF-1.7\n", "limited.pdf")


def test_sync_review_does_not_expose_internal_exception(monkeypatch):
    import app.api as api

    def boom(*_args, **_kwargs):
        raise RuntimeError("internal-secret-path")

    monkeypatch.setattr(dependencies.get_agent(), "review", boom)
    response = TestClient(api.app).post(
        "/review",
        files={"file": ("contract.txt", "合同正文".encode("utf-8"), "text/plain")},
    )

    assert response.status_code == 500
    assert "internal-secret-path" not in response.text
