"""Render the current reviewed contract text as an editable DOCX draft."""
from __future__ import annotations

import io

from docx import Document

from app.models import ReviewReport


def render_modified_contract_docx(report: ReviewReport) -> bytes:
    """Return the report's current full text as a simple editable DOCX."""
    document = Document()
    document.core_properties.title = report.contract_name
    normalized = report.full_text.replace("\r\n", "\n").replace("\r", "\n")
    paragraphs = normalized.split("\n\n") if normalized else [""]
    for block in paragraphs:
        paragraph = document.add_paragraph()
        lines = block.split("\n")
        for index, line in enumerate(lines):
            if index:
                paragraph.add_run().add_break()
            paragraph.add_run(line)
    output = io.BytesIO()
    document.save(output)
    return output.getvalue()
