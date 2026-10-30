"""Exact-source NLTK backport; upstream version and advisory remain visible."""
from __future__ import annotations

import base64
import csv
import hashlib
import importlib.metadata
import importlib.util
import io
import json
import os
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parent


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def manifest() -> dict:
    value = json.loads((ROOT / "manifest.json").read_bytes())
    if sha256((ROOT / "backport.patch").read_bytes()) != value["patch_sha256"]:
        raise RuntimeError("NLTK backport artifact hash mismatch")
    return value


def installation():
    dist = importlib.metadata.distribution("nltk")
    if dist.version != manifest()["version"]:
        raise RuntimeError("NLTK version changed; review the backport before use")
    root = Path(dist.locate_file("")).resolve()
    spec = importlib.util.find_spec("nltk")
    if spec is None or Path(spec.origin or "").resolve() != root / "nltk/__init__.py":
        raise RuntimeError("Imported NLTK differs from the installed distribution")
    return dist, root


def verify_tree(root: Path) -> dict:
    value = manifest()
    for name, hashes in value["files"].items():
        path = root / name
        if not path.resolve().is_relative_to(root.resolve()) or path.is_symlink():
            raise RuntimeError("NLTK backport path escapes installation")
        if not path.is_file() or sha256(path.read_bytes()) != hashes["after"]:
            raise RuntimeError(f"NLTK backport absent or modified: {name}")
    return value


def verify_installation() -> dict:
    _, root = installation()
    return verify_tree(root)


def patched_files(root: Path) -> dict[str, bytes]:
    """Apply unified hunks without offsets/fuzz, accepting only known input hashes."""
    value = manifest()
    sections = re.split(r"(?=^--- a/)", (ROOT / "backport.patch").read_text(encoding="utf-8"), flags=re.M)
    outputs = {}
    for section in filter(None, sections):
        lines = section.splitlines(keepends=True)
        name = lines[0].removeprefix("--- a/").strip()
        if name not in value["files"] or lines[1].strip() != "+++ b/" + name:
            raise RuntimeError("Unexpected backport file")
        path = root / name
        if path.is_symlink() or not path.resolve().is_relative_to(root.resolve()):
            raise RuntimeError("Unsafe NLTK source path")
        data = path.read_bytes()
        hashes = value["files"][name]
        if sha256(data) == hashes["after"]:
            outputs[name] = data
            continue
        if sha256(data) != hashes["before"]:
            raise RuntimeError(f"Unknown NLTK source; refusing patch: {name}")
        original = data.decode("utf-8").splitlines(keepends=True)
        output, cursor = [], 0
        for line in lines[2:]:
            if line.startswith("@@ "):
                match = re.match(r"@@ -(\d+)(?:,\d+)? \+\d+(?:,\d+)? @@", line)
                if match is None:
                    raise RuntimeError("Invalid backport hunk")
                start = int(match[1]) - 1
                if start < cursor:
                    raise RuntimeError("Overlapping backport hunks")
                output.extend(original[cursor:start])
                cursor = start
            elif line.startswith((" ", "-")):
                if cursor >= len(original) or original[cursor] != line[1:]:
                    raise RuntimeError(f"Backport context mismatch: {name}")
                if line[0] == " ":
                    output.append(line[1:])
                cursor += 1
            elif line.startswith("+"):
                output.append(line[1:])
            else:
                raise RuntimeError("Unsupported backport line")
        result = "".join(output + original[cursor:]).encode("utf-8")
        if sha256(result) != hashes["after"]:
            raise RuntimeError(f"Backport result mismatch: {name}")
        outputs[name] = result
    if outputs.keys() != value["files"].keys():
        raise RuntimeError("Incomplete NLTK backport")
    return outputs


def apply_patch() -> dict:
    if any(name == "nltk" or name.startswith("nltk.") for name in __import__("sys").modules):
        raise RuntimeError("Install the NLTK patch in a fresh process before importing NLTK")
    dist, root = installation()
    outputs = patched_files(root)  # Validate every input before changing any file.
    for name, data in outputs.items():
        path = root / name
        temporary = path.with_suffix(".backport-tmp")
        with temporary.open("xb") as stream:
            stream.write(data)
        os.replace(temporary, path)
        for optimization in ("", "1", "2"):
            Path(importlib.util.cache_from_source(str(path), optimization=optimization)).unlink(missing_ok=True)
    # Keep wheel RECORD truthful after replacing the installed sources.
    record_name = next(str(p) for p in dist.files or () if str(p).endswith(".dist-info/RECORD"))
    record_path = root / record_name
    rows = list(csv.reader(io.StringIO(record_path.read_text(encoding="utf-8"))))
    for row in rows:
        if row[0] in outputs:
            data = outputs[row[0]]
            digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode().rstrip("=")
            row[1:] = ["sha256=" + digest, str(len(data))]
    stream = io.StringIO(newline="")
    csv.writer(stream, lineterminator="\n").writerows(rows)
    record_path.write_bytes(stream.getvalue().encode("utf-8"))
    return verify_installation()
