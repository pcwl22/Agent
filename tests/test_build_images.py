"""Build evidence must reject stale source/images and preserve CI gate ownership."""

from copy import deepcopy
import json
from pathlib import Path

import pytest
import yaml

from scripts.build_images import (
    dependency_fingerprint,
    dependency_vertices,
    parse_vertices,
    promote_caches,
    validate_receipt,
)
from scripts.verify_delivery import (
    DeliveryVerification,
    REPOSITORY,
    parser,
    source_identity,
)


def test_build_log_distinguishes_dependency_hits_copies_and_registry_wait():
    log = """#1 [internal] load metadata for docker.io/library/python@sha256:abc
#1 DONE 42.2s
#2 [1/3] FROM docker.io/library/python@sha256:abc
#2 DONE 42.1s
#3 [2/3] RUN python -m pip install --require-hashes -r requirements.lock.txt
#3 CACHED
#4 [3/3] COPY app ./app
#4 DONE 0.2s
#5 [build 4/6] RUN npm ci
#5 DONE 13.5s
"""
    vertices = parse_vertices(log)
    deps = dependency_vertices(vertices)
    assert [(v["cached"], v["seconds"]) for v in deps] == [(True, 0), (False, 13.5)]
    assert (
        next(
            v["seconds"]
            for v in vertices
            if v["instruction"].startswith("load metadata")
        )
        == 42.2
    )
    assert (
        next(v["seconds"] for v in vertices if v["instruction"].startswith("COPY"))
        == 0.2
    )


def receipt_fixture():
    source = {"head": "commit", "manifest_sha256": "manifest"}
    images = {"backend:test": "sha256:backend", "frontend:test": "sha256:frontend"}
    receipt = {
        "schema": "contract-agent-build/v1",
        "status": "passed",
        "source_unchanged": True,
        "source": source,
        "images": images,
        "builds": [
            {
                "component": component,
                "image": image,
                "exit_code": 0,
                "runtime_validated": True,
            }
            for component, image in zip(("backend", "frontend"), images)
        ],
    }
    return source, images, receipt


@pytest.mark.parametrize(
    "mutation",
    [
        "source",
        "head",
        "image",
        "failed",
        "unvalidated",
        "missing",
        "duplicate_component",
        "unstable",
    ],
)
def test_receipt_cannot_validate_different_or_incomplete_builds(tmp_path, mutation):
    source, images, original = receipt_fixture()
    receipt = deepcopy(original)
    if mutation == "source":
        receipt["source"]["manifest_sha256"] = "changed VERSION or Dockerfile"
    elif mutation == "head":
        receipt["source"]["head"] = "previous-commit"
    elif mutation == "image":
        receipt["images"]["backend:test"] = "sha256:overwritten"
    elif mutation == "failed":
        receipt["status"] = "failed"
    elif mutation == "unvalidated":
        receipt["builds"][0]["runtime_validated"] = False
    elif mutation == "missing":
        receipt["builds"].pop()
    elif mutation == "duplicate_component":
        receipt["builds"][1]["component"] = "backend"
    else:
        receipt["source_unchanged"] = False
    path = tmp_path / "receipt.json"
    path.write_text(json.dumps(receipt))
    with pytest.raises(RuntimeError):
        validate_receipt(path, source, images)


def test_matching_receipt_validates_real_build_and_loaded_images(tmp_path):
    source, images, receipt = receipt_fixture()
    path = tmp_path / "receipt.json"
    path.write_text(json.dumps(receipt))
    assert validate_receipt(path, source, images)["status"] == "passed"


def test_delivery_rejects_bad_build_receipt_before_creating_resources(
    tmp_path, monkeypatch
):
    source, images, receipt = receipt_fixture()
    receipt["status"] = "failed"
    path = tmp_path / "build.json"
    path.write_text(json.dumps(receipt))
    args = parser().parse_args(
        [
            "--output-dir",
            str(tmp_path),
            "--skip-build",
            "--build-receipt",
            str(path),
            "--backend-image",
            "backend:test",
            "--frontend-image",
            "frontend:test",
        ]
    )
    run = DeliveryVerification(args)
    monkeypatch.setattr("scripts.verify_delivery.source_identity", lambda root: source)
    monkeypatch.setattr(
        run,
        "command",
        lambda *args, **kwargs: (
            images[args[3]].encode()
            if args[:3] == ("docker", "image", "inspect")
            else b"29.8"
        ),
    )
    touched = []
    monkeypatch.setattr(run, "configure_network", lambda: touched.append(True))
    with pytest.raises(RuntimeError, match="not a successful"):
        run.start_stack()
    assert touched == [] and not run.started


def test_build_identity_includes_recipe_version_context_and_backport():
    files = source_identity(REPOSITORY)["files"]
    assert {
        "Dockerfile",
        ".dockerignore",
        "VERSION",
        "alembic.ini",
        "frontend/.dockerignore",
        "frontend/index.html",
        "frontend/vite.config.ts",
        "frontend/tsconfig.json",
        "security/nltk_backport/manifest.json",
    } <= files.keys()


def fingerprint_fixture(root):
    names = [
        "Dockerfile",
        ".dockerignore",
        "requirements.txt",
        "requirements.lock.txt",
        "scripts/apply_nltk_patch.py",
        "security/patch.txt",
        "frontend/Dockerfile",
        "frontend/.dockerignore",
        "frontend/package.json",
        "frontend/package-lock.json",
    ]
    for name in names:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(name)


@pytest.mark.parametrize(
    "component,name",
    [
        ("backend", "Dockerfile"),
        ("backend", "requirements.lock.txt"),
        ("backend", "security/patch.txt"),
        ("backend", "scripts/apply_nltk_patch.py"),
        ("backend", ".dockerignore"),
        ("frontend", "frontend/package-lock.json"),
        ("frontend", "frontend/Dockerfile"),
    ],
)
def test_control_inputs_invalidate_dependency_cache_key(tmp_path, component, name):
    fingerprint_fixture(tmp_path)
    before = dependency_fingerprint(tmp_path, component, "linux/amd64")
    path = tmp_path / name
    path.write_text(path.read_text() + "changed")
    assert before != dependency_fingerprint(tmp_path, component, "linux/amd64")


def test_platform_changes_key_but_application_version_does_not(tmp_path):
    fingerprint_fixture(tmp_path)
    before = dependency_fingerprint(tmp_path, "backend", "linux/amd64")
    (tmp_path / "VERSION").write_text("next release")
    assert before == dependency_fingerprint(tmp_path, "backend", "linux/amd64")
    assert before != dependency_fingerprint(tmp_path, "backend", "linux/arm64")


def test_ci_keeps_verification_isolated_and_pr_caches_read_only():
    # BaseLoader preserves YAML's `on` key rather than treating it as a boolean.
    ci = yaml.load(
        (REPOSITORY / ".github/workflows/ci.yml").read_text(), Loader=yaml.BaseLoader
    )
    assert ci["on"]["push"]["branches"] == ["main"]
    assert "pull_request" in ci["on"] and "workflow_dispatch" in ci["on"]
    core = ci["jobs"]["verification-core"]["steps"]
    assert any("requirements-verification.lock.txt" in s.get("run", "") for s in core)
    assert any("--confcutdir=tests/verification" in s.get("run", "") for s in core)
    for job in ("backend-unit-and-evaluation", "postgres-integration"):
        tests = [
            s["run"] for s in ci["jobs"][job]["steps"] if "pytest" in s.get("run", "")
        ]
        assert tests and all("--ignore=tests/verification" in s for s in tests)
    release = yaml.load(
        (REPOSITORY / ".github/workflows/release-quality.yml").read_text(),
        Loader=yaml.BaseLoader,
    )
    steps = release["jobs"]["public-quality"]["steps"]
    saves = [s for s in steps if s.get("uses", "").startswith("actions/cache/save@")]
    assert len(saves) == 2
    restores = [
        s for s in steps if s.get("uses", "").startswith("actions/cache/restore@")
    ]
    assert {s["with"]["path"] for s in saves} == {s["with"]["path"] for s in restores}
    assert all(
        "github.event_name != 'pull_request'" in s["if"]
        and "refs/heads/main" in s["if"]
        for s in saves
    )
    assert any(
        "--build-receipt" in s.get("run", "") and "scripts.verify_delivery" in s["run"]
        for s in steps
    )
    assert any(
        "--build-receipt" in s.get("run", "") and "scripts.verify_admission" in s["run"]
        for s in steps
    )


def test_cache_publication_uses_restore_path_and_keeps_previous_cache(tmp_path):
    for component in ("backend", "frontend"):
        old, new = tmp_path / component / "input", tmp_path / component / "output"
        old.mkdir(parents=True)
        new.mkdir()
        (old / "index.json").write_text('"old"')
        (new / "index.json").write_text('"new"')
    promoted = promote_caches(tmp_path)
    for row in promoted:
        assert (
            tmp_path / row["component"] / "input" / "index.json"
        ).read_text() == '"new"'
        assert (tmp_path / row["component"] / "output").exists() is False
        assert (Path(row["previous"]) / "index.json").read_text() == '"old"'


def test_missing_cache_output_does_not_move_either_existing_cache(tmp_path):
    for component in ("backend", "frontend"):
        incoming = tmp_path / component / "input"
        incoming.mkdir(parents=True)
        (incoming / "index.json").write_text('"old"')
    output = tmp_path / "backend" / "output"
    output.mkdir()
    (output / "index.json").write_text('"new"')
    with pytest.raises(RuntimeError, match="Missing new cache"):
        promote_caches(tmp_path)
    assert all(
        (tmp_path / component / "input" / "index.json").read_text() == '"old"'
        for component in ("backend", "frontend")
    )
