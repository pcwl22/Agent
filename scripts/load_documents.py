"""Small synthetic Chinese document fixtures for the isolated load runner."""

from __future__ import annotations

import io
from functools import lru_cache


MIME_TYPES = {
    "txt": "text/plain",
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}


@lru_cache(maxsize=32)
def document_bytes(text: str, format_name: str) -> bytes:
    if format_name == "txt":
        return text.encode("utf-8")
    output = io.BytesIO()
    if format_name == "docx":
        from docx import Document

        document = Document()
        for line in text.splitlines():
            document.add_paragraph(line)
        document.save(output)
    elif format_name == "pdf":
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.cidfonts import UnicodeCIDFont
        from reportlab.pdfgen.canvas import Canvas

        pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
        canvas = Canvas(output, invariant=1)
        y = 800
        for paragraph in text.splitlines():
            # Fixed width CJK lines make both extraction and page count predictable.
            for offset in range(0, len(paragraph), 36):
                if y < 50:
                    canvas.showPage()
                    y = 800
                canvas.setFont("STSong-Light", 12)
                canvas.drawString(40, y, paragraph[offset : offset + 36])
                y -= 18
        canvas.save()
    else:
        raise ValueError("Unsupported synthetic document format")
    return output.getvalue()
