"""Failure recovery and deployment isolation for the delivery verification CLI."""

import json
import subprocess

import pytest
import yaml

from scripts.verify_delivery import DeliveryVerification, parser


def verification(tmp_path):
    args = parser().parse_args(["--output-dir", str(tmp_path)])
    return DeliveryVerification(args)


def test_each_run_uses_independent_resources_and_an_empty_env_file(tmp_path):
    first, second = verification(tmp_path), verification(tmp_path)
    assert first.project != second.project
    assert first.restore_volume != second.restore_volume
    assert first.env_file.read_bytes() == b""
    config = yaml.safe_load(first.compose_file.read_text(encoding="utf-8"))
    assert all(
        not service.get("container_name") for service in config["services"].values()
    )
    assert config["services"]["frontend"]["ports"] == ["127.0.0.1::8080"]
    assert "ports" not in config["services"]["worker"]
    assert config["services"]["worker"]["environment"]["WORKER_METRICS_PORT"] == "9101"
    assert all("external" not in volume for volume in config["volumes"].values())


def test_partial_start_failure_still_collects_logs_and_cleans_project(
    tmp_path, monkeypatch
):
    run = verification(tmp_path)
    calls = []

    def fail():
        run.started = True
        raise RuntimeError("partial start failed")

    def compose(*args, **kwargs):
        calls.append(args)
        if args[0] == "logs":
            raise RuntimeError("logging unavailable")
        return b""

    monkeypatch.setattr(run, "verify", fail)
    monkeypatch.setattr(run, "compose", compose)
    monkeypatch.setattr(run, "command", lambda *a, **kw: b"")
    assert run.run() == 1
    evidence = json.loads((run.output / "result.json").read_text())
    assert evidence["error"] == "partial start failed"
    assert evidence["log_collection_error"] == "logging unavailable"
    assert ("--profile", "*", "down", "-v", "--remove-orphans") in calls


def test_project_cleanup_failure_does_not_prevent_restored_volume_cleanup(
    tmp_path, monkeypatch
):
    run = verification(tmp_path)
    calls = []

    def verify():
        run.started = True
        run.restore_volume_created = True

    def compose(*args, **kwargs):
        if "down" in args:
            raise RuntimeError("project cleanup failed")
        return b""

    def command(*args, **kwargs):
        calls.append(args)
        return b""

    monkeypatch.setattr(run, "verify", verify)
    monkeypatch.setattr(run, "compose", compose)
    monkeypatch.setattr(run, "command", command)
    assert run.run() == 1
    assert ("docker", "volume", "rm", run.restore_volume) in calls
    evidence = json.loads((run.output / "result.json").read_text())
    assert evidence["cleanup_errors"] == ["project cleanup failed"]


def test_command_timeout_preserves_redacted_evidence(tmp_path, monkeypatch):
    run = verification(tmp_path)

    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired(args[0], 1, stderr=run.password.encode())

    monkeypatch.setattr(subprocess, "run", timeout)
    with pytest.raises(RuntimeError, match="timed out"):
        run.command("docker", "version", timeout=1)
    log = next(run.output.glob("command-*.log")).read_text()
    assert "<redacted>" in log
    assert run.password not in log


def test_address_guard_cleanup_runs_when_copy_helper_cleanup_fails(
    tmp_path, monkeypatch
):
    run = verification(tmp_path)
    run.started = True
    calls = []

    def command(*args, **kwargs):
        calls.append(args)
        if args == ("docker", "rm", "-f", run.copy_container):
            raise RuntimeError("copy helper busy")
        return b"container-id" if any(a.startswith("name=^/") for a in args) else b""

    monkeypatch.setattr(run, "compose", lambda *a, **kw: b"")
    monkeypatch.setattr(run, "command", command)
    assert run.cleanup() == ["copy helper busy"]
    assert ("docker", "rm", "-f", run.address_guard) in calls


@pytest.mark.parametrize("resource,arguments", [
    ("containers", ("ps", "-a", "-q")),
    ("volumes", ("volume", "ls", "-q")),
    ("networks", ("network", "ls", "-q")),
])
def test_cleanup_reports_profile_or_resource_remnants(tmp_path, monkeypatch, resource, arguments):
    run = verification(tmp_path)
    run.started = True
    compose_calls = []
    monkeypatch.setattr(run, "compose", lambda *args, **kw: compose_calls.append(args) or b"")

    def command(*args, **kwargs):
        return b"leftover" if args == (
            "docker", *arguments, "--filter", "label=com.docker.compose.project=" + run.project,
        ) else b""

    monkeypatch.setattr(run, "command", command)
    assert run.cleanup() == ["Verification project still has " + resource]
    assert ("--profile", "*", "down", "-v", "--remove-orphans") in compose_calls


@pytest.mark.parametrize("value", ["0", "-1"])
def test_query_count_must_be_positive(value):
    with pytest.raises(SystemExit):
        parser().parse_args(["--query-count", value])


def test_network_uses_docker_selected_subnet_and_cleans_probe_on_failure(
    tmp_path, monkeypatch
):
    run = verification(tmp_path)
    calls = []

    def command(*args, **kwargs):
        calls.append(args)
        return (
            b'[{"Subnet":"172.31.0.0/16"}]'
            if args[:3] == ("docker", "network", "inspect")
            else b""
        )

    monkeypatch.setattr(run, "command", command)
    run.configure_network()
    config = yaml.safe_load(run.compose_file.read_text(encoding="utf-8"))
    assert config["networks"]["default"]["ipam"]["config"] == [
        {"subnet": "172.31.0.0/16"}
    ]
    assert not run.subnet_probe_created
    # An interrupted subnet discovery must clean up even before compose up.
    run.subnet_probe_created = True
    assert run.cleanup() == []
    assert calls[-1] == ("docker", "network", "rm", run.subnet_probe)
