from copy import deepcopy
from pathlib import Path
import shutil

import pytest

from scripts.audit_dependencies import classify_findings
from security.nltk_backport import installation, manifest, patched_files, verify_tree


def copy_sources(tmp_path):
    _, source = installation()
    for name in manifest()["files"]:
        destination = tmp_path / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source / name, destination)
    return tmp_path


def test_patch_verification_rejects_single_file_tampering(tmp_path):
    root = copy_sources(tmp_path)
    assert verify_tree(root)["version"] == "3.10.3"
    with (root / "nltk/tag/perceptron.py").open("ab") as stream:
        stream.write(b"\n# tampered\n")
    with pytest.raises(RuntimeError, match="absent or modified"):
        verify_tree(root)
    with pytest.raises(RuntimeError, match="Unknown NLTK source"):
        patched_files(root)


def test_patch_reinstall_is_idempotent(tmp_path):
    root = copy_sources(tmp_path)
    outputs = patched_files(root)
    assert all((root / name).read_bytes() == content for name, content in outputs.items())


def test_audit_only_accounts_for_specific_verified_remediation():
    known = {"id": "PYSEC-2026-3740", "aliases": ["CVE-2026-81726"]}
    new = {"id": "GHSA-new-nltk-advisory", "aliases": []}
    report = {"dependencies": [
        {"name": "nltk", "version": "3.10.3", "vulns": [known, new]},
        {"name": "other", "version": "1", "vulns": [known]},
    ]}
    unresolved, remediated = classify_findings(report, manifest())
    assert len(remediated) == 1
    assert len(unresolved) == 2
    for change in ({"version": "3.10.4"}, {"skip_reason": "could not audit"}):
        bad = deepcopy(report)
        bad["dependencies"][0].update(change)
        with pytest.raises(ValueError):
            classify_findings(bad, manifest())
    with pytest.raises(ValueError, match="missing NLTK"):
        classify_findings({"dependencies": report["dependencies"][1:]}, manifest())


def test_all_installation_paths_apply_the_backport():
    root = Path(__file__).resolve().parents[1]
    for workflow in (root / ".github/workflows").glob("*.yml"):
        content = workflow.read_text(encoding="utf-8")
        installs = content.count("--require-hashes -r requirements-dev.lock.txt")
        assert content.count("python scripts/apply_nltk_patch.py") == installs
    docker = (root / "Dockerfile").read_text(encoding="utf-8")
    assert "python scripts/apply_nltk_patch.py" in docker
    assert "python -m unittest security.nltk_backport.regression -q" in docker
