"""Isolated DOCX extraction worker used by :mod:`app.parser`."""
from __future__ import annotations

import sys

from app.parser import ContractLimitError, _extract_docx_bytes
from app.parser_resource_limits import apply_parser_resource_limits


if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")


def main() -> int:
    apply_parser_resource_limits()
    try:
        text = _extract_docx_bytes(sys.stdin.buffer.read())
    except ContractLimitError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001 - parent receives only a generic failure
        print(str(exc), file=sys.stderr)
        return 1
    sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
