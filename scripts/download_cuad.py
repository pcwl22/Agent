"""Download CUAD data.zip from the official GitHub repository.

The script stores raw data only; parsing/evaluation reads the CUAD JSON in its
original format.
"""
from __future__ import annotations

import sys
import urllib.request
import zipfile
from pathlib import Path

URL = "https://github.com/TheAtticusProject/cuad/raw/main/data.zip"


def main() -> int:
    root = Path(__file__).resolve().parent.parent
    raw_dir = root / "data" / "external" / "cuad"
    raw_dir.mkdir(parents=True, exist_ok=True)
    zip_path = raw_dir / "data.zip"

    print(f"Downloading {URL}")
    urllib.request.urlretrieve(URL, zip_path)
    print(f"Saved {zip_path}")

    with zipfile.ZipFile(zip_path) as zf:
        zf.extractall(raw_dir)
    print(f"Extracted to {raw_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
