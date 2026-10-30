"""Audit locked dependencies, accounting for an exact, tested source remediation.

The raw pip-audit JSON and CycloneDX SBOM retain the upstream advisory. Only this
known advisory on this installed, hash-verified NLTK version can be accounted for.
Any skipped dependency, new advisory, changed code or failed test fails the gate.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from security.nltk_backport import sha256, verify_installation


def classify_findings(report: dict, verified: dict) -> tuple[list[dict], list[dict]]:
    unresolved, remediated = [], []
    identities = {verified["advisory"], *verified["aliases"]}
    dependencies = report.get("dependencies")
    if not isinstance(dependencies, list) or not dependencies:
        raise ValueError("Audit returned no dependency inventory")
    saw_nltk = False
    for dependency in dependencies:
        if dependency.get("skip_reason"):
            raise ValueError(f"Audit skipped dependency: {dependency.get('name')}")
        name, version = dependency["name"], dependency["version"]
        if name == "nltk":
            saw_nltk = True
            if version != verified["version"]:
                raise ValueError("Audited NLTK version differs from patched installation")
        for vulnerability in dependency["vulns"]:
            finding = {"package": name, "version": version, **vulnerability}
            advisory_ids = {vulnerability["id"], *vulnerability.get("aliases", [])}
            fixed_locally = name == "nltk" and bool(identities & advisory_ids)
            (remediated if fixed_locally else unresolved).append(finding)
    if not saw_nltk:
        raise ValueError("Audit inventory is missing NLTK")
    return unresolved, remediated


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--requirements", type=Path, default=ROOT / "requirements.lock.txt")
    parser.add_argument("--output-dir", type=Path, default=ROOT / "artifacts")
    args = parser.parse_args()
    verified = verify_installation()
    subprocess.run([sys.executable, "-m", "unittest", "security.nltk_backport.regression", "-q"], cwd=ROOT, check=True, timeout=120)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    # Equivalent to pip-audit -r requirements.lock.txt; no --ignore-vuln.
    prefix = [sys.executable, "-m", "pip_audit", "-r", str(args.requirements), "--disable-pip", "--require-hashes"]
    raw = args.output_dir / "python-audit.json"
    sbom = args.output_dir / "python-sbom.cdx.json"
    for format_name, destination in (("json", raw), ("cyclonedx-json", sbom)):
        destination.unlink(missing_ok=True)
        result = subprocess.run(prefix + ["--format", format_name, "--output", str(destination)], cwd=ROOT, timeout=600)
        if result.returncode not in (0, 1) or not destination.is_file():
            raise RuntimeError("Dependency audit failed to produce a complete report")
    verify_installation()  # Recheck after executing the probes and external auditor.
    unresolved, remediated = classify_findings(json.loads(raw.read_bytes()), verified)
    evidence = {
        "patch_id": verified["patch_id"], "patch_sha256": verified["patch_sha256"],
        "source_hashes_verified": verified["files"], "security_regressions": "passed",
        "requirements_sha256": sha256(args.requirements.read_bytes()),
        "raw_audit_sha256": sha256(raw.read_bytes()), "sbom_sha256": sha256(sbom.read_bytes()),
        "remediated": remediated, "unresolved": unresolved,
    }
    (args.output_dir / "python-remediation.json").write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
    print(f"Dependency audit: {len(remediated)} verified local remediation(s), {len(unresolved)} unresolved finding(s)")
    return int(bool(unresolved))


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        raise SystemExit(str(exc)) from None
