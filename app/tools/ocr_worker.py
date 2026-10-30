"""Optional isolated PaddleOCR subprocess for scanned PDFs."""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path


def main() -> int:
    try:
        from paddleocr import PaddleOCR  # type: ignore[import-not-found]

        with tempfile.TemporaryDirectory(prefix="contract-ocr-") as root:
            pdf_path = Path(root) / "document.pdf"
            pdf_path.write_bytes(sys.stdin.buffer.read())
            ocr = PaddleOCR(
                use_doc_orientation_classify=False,
                use_doc_unwarping=False,
                use_textline_orientation=False,
            )
            lines: list[str] = []
            for index, result in enumerate(ocr.predict(str(pdf_path))):
                output = Path(root) / f"page-{index}.json"
                result.save_to_json(str(output))
                record = json.loads(output.read_text(encoding="utf-8"))
                lines.extend(str(text) for text in record.get("res", {}).get("rec_texts", []))
            sys.stdout.buffer.write("\n".join(lines).encode("utf-8"))
        return 0
    except Exception:  # noqa: BLE001
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
