"""Fetch the pinned public archive or verify an existing copy, with a receipt."""

from __future__ import annotations

import argparse
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import urlopen

from eval.contract_nli.dataset import (
    ARCHIVE_SHA256,
    SOURCE_PAGE,
    SOURCE_URL,
    verify_archive,
)


def download(target: Path) -> dict:
    target.parent.mkdir(parents=True, exist_ok=True)
    retrieved_at = None
    if not target.exists():
        # A unique temporary file prevents incomplete downloads from masquerading as a release.
        with tempfile.NamedTemporaryFile(
            dir=target.parent, suffix=".download", delete=False
        ) as stream:
            temporary = Path(stream.name)
            try:
                with urlopen(SOURCE_URL, timeout=60) as response:
                    total = 0
                    while chunk := response.read(1024 * 1024):
                        total += len(chunk)
                        if total > 100 * 1024 * 1024:
                            raise ValueError("archive exceeds expected download limit")
                        stream.write(chunk)
            except BaseException:
                stream.close()
                temporary.unlink(missing_ok=True)
                raise
        try:
            verify_archive(temporary)
            # Same-directory hard link publishes the complete file atomically without replacing an existing copy.
            os.link(temporary, target)
            retrieved_at = datetime.now(timezone.utc).isoformat()
        finally:
            temporary.unlink(missing_ok=True)
    verify_archive(target)
    receipt_path = target.with_suffix(".receipt.json")
    if receipt_path.exists():
        old = json.loads(receipt_path.read_text(encoding="utf-8"))
        if old.get("archive_sha256") == ARCHIVE_SHA256:
            retrieved_at = old.get("retrieved_at") or retrieved_at
    receipt = {
        "source_url": SOURCE_URL,
        "source_page": SOURCE_PAGE,
        "license": "CC-BY-4.0",
        "archive_sha256": ARCHIVE_SHA256,
        "bytes": target.stat().st_size,
        "retrieved_at": retrieved_at,
        "verified_at": datetime.now(timezone.utc).isoformat(),
        "local_file_mtime": datetime.fromtimestamp(
            target.stat().st_mtime, timezone.utc
        ).isoformat(),
        "note": "retrieved_at is unknown for a pre-existing copy without a receipt; mtime is not independent provenance",
    }
    receipt_path.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    return receipt


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("data/external/contract_nli/contract-nli.zip"),
    )
    args = parser.parse_args()
    print(json.dumps(download(args.output), indent=2))


if __name__ == "__main__":
    main()
