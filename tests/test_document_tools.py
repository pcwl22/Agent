"""Optional OCR is invoked only for a PDF with no usable text layer."""
from __future__ import annotations

from subprocess import CompletedProcess

from app.config import settings
from app.tools import document_tools


def test_ocr_fallback_for_scanned_pdf(tmp_path, monkeypatch):
    path = tmp_path / "scan.pdf"
    path.write_bytes(b"%PDF-scanned")
    monkeypatch.setattr(settings, "ocr_enabled", True)
    monkeypatch.setattr(document_tools.parser, "extract_text_from_bytes", lambda *_args: "")
    calls = []

    def fake_run(command, **kwargs):
        calls.append((command, kwargs["input"]))
        return CompletedProcess(command, 0, stdout="识别出的合同文字".encode(), stderr=b"")

    monkeypatch.setattr(document_tools.subprocess, "run", fake_run)
    assert document_tools.extract_document_text(str(path), path.name) == "识别出的合同文字"
    assert calls[0][1] == b"%PDF-scanned"


def test_ocr_stays_off_when_text_layer_exists(tmp_path, monkeypatch):
    path = tmp_path / "normal.pdf"
    path.write_bytes(b"%PDF-normal")
    monkeypatch.setattr(settings, "ocr_enabled", True)
    monkeypatch.setattr(document_tools.parser, "extract_text_from_bytes", lambda *_args: "正文")
    monkeypatch.setattr(document_tools.subprocess, "run", lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError()))
    assert document_tools.extract_document_text(str(path), path.name) == "正文"
