"""Check the isolated P0/P1 interpreter and installed versions against its lock."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from importlib import metadata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def check() -> dict:
    lock = ROOT / "requirements-verification.lock.txt"
    pins = re.findall(
        r"^([\w.-]+)==([^\s\\]+)", lock.read_text(encoding="utf-8"), re.MULTILINE
    )
    if not pins:
        raise ValueError("verification lock contains no packages")
    packages = {}
    for package, expected in pins:
        try:
            installed = metadata.version(package)
        except metadata.PackageNotFoundError:
            installed = None
        packages[package] = {
            "expected": expected,
            "installed": installed,
            "matches": installed == expected,
        }
    version_ok = sys.version_info[:2] == (3, 12)
    isolated = sys.prefix != sys.base_prefix
    return {
        "python": sys.version.split()[0],
        "python_3_12": version_ok,
        "isolated_venv": isolated,
        "lock_sha256": hashlib.sha256(lock.read_bytes()).hexdigest(),
        "packages": packages,
        "passed": version_ok
        and isolated
        and all(item["matches"] for item in packages.values()),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = check()
    text = json.dumps(result, indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text, encoding="utf-8")
    print(text)
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
