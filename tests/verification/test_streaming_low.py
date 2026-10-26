"""Actual fixed-low request, unchanged messages, strict no-fallback gates."""

import io
import json
import sys
from types import SimpleNamespace
from urllib.error import HTTPError

import pytest
from test_flat_citation_pilot import prepared
from test_flat_citations import action
from test_glm_single_source_pilot import glm_prepared
from test_streaming_120 import extended
from test_streaming_diagnostic import opener
from test_streaming_json import json_prepared
from test_streaming_provider import successful

from app.verification import single_stream_low as low
from app.verification import streaming_provider as transport
from app.verification.request_journal import fingerprint
from scripts import run_flat_citation_pilot as pilot
from scripts import run_streaming_diagnostic as cli

__all__ = ["extended", "glm_prepared", "json_prepared", "prepared"]


@pytest.fixture
def low_prepared(extended):
    old, _, profile, tasks = extended
    previous = pilot.validate(old)
    root = old.parent / "stream-low"
    plan = pilot.prepare(
        root,
        pilot.Path(previous["source_root"]),
        profile,
        source_protocol=low.VERSION,
        request_timeout=120,
    )
    assert all(
        plan[k] == previous[k]
        for k in (
            "config",
            "settings",
            "inputs_sha256",
            "planned_case_ids",
            "diagnostic_budget",
        )
    )
    assert (
        plan["provider"]["transport"]["prompt_sha256"]
        == previous["provider"]["transport"]["prompt_sha256"]
    )
    assert plan["provider"]["transport"]["body_options"] == {
        **previous["provider"]["transport"]["body_options"],
        "reasoning_effort": "low",
    }
    return root, old, profile, tasks


def test_default_client_sends_fixed_low_and_same_messages_with_two_replays(
    low_prepared, monkeypatch
):
    root, old, profile, tasks = low_prepared
    sequences = [successful(json.dumps(action(t))) for t in tasks[:2]]
    sent = opener(monkeypatch, sequences)
    pilot.execute(root, profile)
    baseline_sent = opener(
        monkeypatch, [successful(json.dumps(action(t))) for t in tasks[:2]]
    )
    pilot.execute(old, profile)
    assert len(sent) == len(baseline_sent) == 2
    assert sent == [{**body, "reasoning_effort": "low"} for body in baseline_sent]
    assert all("thinking" not in body for body in sent)
    summary = pilot.audit(root, root / "analysis")
    assert summary["public_completed"] == summary["joint_exact_correct"] == 1
    assert summary == pilot.audit(root, root / "recheck")
    with pytest.raises(ValueError, match="never resend"):
        pilot.execute(root, profile)


def test_rehashed_low_wire_parameter_tamper_is_rejected(low_prepared, monkeypatch):
    root, _, profile, tasks = low_prepared
    opener(monkeypatch, [successful(json.dumps(action(t))) for t in tasks[:2]])
    pilot.execute(root, profile)
    target = next(
        p for p in (root / "wire").glob("*.json") if not p.name.endswith(".events.json")
    )
    record = pilot.read(target)
    record["binding"]["body_options"]["reasoning_effort"] = "high"
    record["binding"]["body_options_sha256"] = fingerprint(
        record["binding"]["body_options"]
    )
    record["binding_sha256"] = fingerprint(record["binding"])
    pilot.atomic_json(target, record)
    with pytest.raises(ValueError, match="wire binding differs"):
        pilot.audit(root, root / "analysis")


def test_http400_rejects_low_without_default_fallback_or_error_body(
    low_prepared, monkeypatch
):
    root, _, profile, _ = low_prepared
    sent = []

    def open_request(request, timeout):
        sent.append(json.loads(request.data))
        raise HTTPError(
            profile.endpoint,
            400,
            "Bad Request",
            {},
            io.BytesIO(b"private unsupported body"),
        )

    monkeypatch.setattr(
        transport, "build_opener", lambda *args: SimpleNamespace(open=open_request)
    )
    state = pilot.execute(root, profile)
    assert state["reason"] == "HTTP_400" and len(sent) == 1
    assert sent[0]["reasoning_effort"] == "low"
    summary = pilot.audit(root, root / "analysis")
    assert not summary["smoke_gate_passed"] and summary["public_cases_collected"] == 0
    assert all(
        b"private unsupported body" not in p.read_bytes()
        for p in root.rglob("*")
        if p.is_file()
    )


@pytest.mark.parametrize("kind", ["fenced", "bad_quote"])
def test_low_effort_never_loosens_terminal_gates(low_prepared, monkeypatch, kind):
    root, _, profile, tasks = low_prepared
    if kind == "fenced":
        sequences = [successful("```json\n" + json.dumps(action(tasks[0])) + "\n```")]
    else:
        bad = action(tasks[1])
        bad["citations"][0]["quote"] = "invented source"
        sequences = [
            successful(json.dumps(action(tasks[0]))),
            successful(json.dumps(bad)),
        ]
    sent = opener(monkeypatch, sequences)
    pilot.execute(root, profile)
    summary = pilot.audit(root, root / "analysis")
    assert summary["public_completed"] == 0
    assert len(sent) == (1 if kind == "fenced" else 2)


@pytest.mark.parametrize("prompt,timeout", [("original", "120"), ("json-only", "60")])
def test_cli_rejects_invalid_low_combination_before_profile_loading(
    tmp_path, monkeypatch, prompt, timeout
):
    def no_profile(*args, **kwargs):
        raise AssertionError("profile must not load")

    monkeypatch.setattr(cli.ProviderConfig, "from_env", no_profile)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "stream",
            "prepare",
            "--output",
            str(tmp_path / "unused"),
            "--prompt-version",
            prompt,
            "--request-timeout",
            timeout,
            "--reasoning-effort",
            "low",
        ],
    )
    with pytest.raises(ValueError, match="low effort requires"):
        cli.main()
    assert not (tmp_path / "unused").exists()


def test_cli_explicit_low_selects_correct_frozen_transport(low_prepared, monkeypatch):
    root, _, profile, tasks = low_prepared
    monkeypatch.setattr(cli.ProviderConfig, "from_env", lambda *args, **kwargs: profile)
    argv = [
        "stream",
        "execute",
        "--output",
        str(root),
        "--prompt-version",
        "json-only",
        "--request-timeout",
        "120",
    ]
    monkeypatch.setattr(sys, "argv", argv)
    with pytest.raises(ValueError, match="prompt differs"):
        cli.main()
    assert not (root / "journal.sqlite3").exists()
    sent = opener(monkeypatch, [successful(json.dumps(action(t))) for t in tasks[:2]])
    monkeypatch.setattr(sys, "argv", argv + ["--reasoning-effort", "low"])
    cli.main()
    assert len(sent) == 2 and all(body["reasoning_effort"] == "low" for body in sent)


def test_low_protocol_cannot_prepare_with60_default(extended):
    old, _, profile, _ = extended
    root = old.parent / "low60"
    with pytest.raises(ValueError, match="120-second diagnostic"):
        pilot.prepare(
            root,
            pilot.Path(pilot.validate(old)["source_root"]),
            profile,
            source_protocol=low.VERSION,
        )
    assert not root.exists()
