"""Explicit extended budget, same messages, bounded calls and strict replay."""

import json
import sys
from dataclasses import replace

import pytest
from test_flat_citation_pilot import prepared
from test_flat_citations import action
from test_glm_single_source_pilot import glm_prepared
from test_streaming_diagnostic import opener
from test_streaming_json import json_prepared
from test_streaming_provider import client, successful

from app.verification import flat_citations as flat
from app.verification import single_source as single
from app.verification import single_stream as original
from app.verification import single_stream_json as version
from app.verification import streaming_provider as transport
from app.verification.agent import AgentConfig
from app.verification.baseline import Budget, RunConfig, digest
from app.verification.provider import Completion, ProviderError
from scripts import run_flat_citation_pilot as pilot
from scripts import run_streaming_diagnostic as cli

__all__ = ["glm_prepared", "json_prepared", "prepared"]


@pytest.fixture
def extended(json_prepared):
    old, profile, tasks = json_prepared
    previous = pilot.validate(old)
    root = old.parent / "stream-120"
    plan = pilot.prepare(
        root,
        pilot.Path(previous["source_root"]),
        profile,
        source_protocol=version.VERSION,
        request_timeout=120,
    )
    assert plan["provider"] == previous["provider"]
    assert plan["inputs_sha256"] == previous["inputs_sha256"]
    assert plan["planned_case_ids"] == previous["planned_case_ids"]
    assert {
        k: v
        for k, v in plan["config"].items()
        if k not in ("request_timeout", "max_seconds")
    } == {
        k: v
        for k, v in previous["config"].items()
        if k not in ("request_timeout", "max_seconds")
    }
    assert {k: v for k, v in plan["settings"].items() if k != "max_seconds"} == {
        k: v for k, v in previous["settings"].items() if k != "max_seconds"
    }
    return root, old, profile, tasks


def test_actual_default_transport_receives120_and_user_messages_are_unchanged(
    extended, monkeypatch
):
    root, old, profile, tasks = extended
    sent = opener(monkeypatch, [successful(json.dumps(action(t))) for t in tasks[:2]])
    build = transport.build_opener
    timeouts = []

    class Proxy:
        def open(self, request, timeout):
            timeouts.append(timeout)
            return build().open(request, timeout)

    monkeypatch.setattr(transport, "build_opener", lambda *args: Proxy())
    pilot.execute(root, profile)
    assert len(sent) == len(timeouts) == 2 and all(119 < t <= 120 for t in timeouts)
    previous = pilot.validate(old)
    config = replace(RunConfig(**previous["config"]), min_request_interval=0)
    settings = AgentConfig.model_validate(previous["settings"])
    for task, request in zip(tasks[:2], sent, strict=True):
        captured = []

        class Offline:
            def complete(self, messages, *, captured=captured, task=task, **kwargs):
                captured.append(messages.copy())
                return Completion(json.dumps(action(task)), None, None, "stop", None)

        version.execute_initial(
            task, Offline(), config, Budget(config), settings=settings
        )
        normalized = [dict(m) for m in request["messages"]]
        metadata = json.loads(normalized[1]["content"])
        previous_metadata = json.loads(captured[0][1]["content"])
        assert metadata["budgets"]["max_seconds"] == 150
        assert previous_metadata["budgets"]["max_seconds"] == 120
        metadata["budgets"]["max_seconds"] = previous_metadata["budgets"]["max_seconds"]
        normalized[1]["content"] = json.dumps(metadata, ensure_ascii=False)
        assert normalized == captured[0]
    summary = pilot.audit(root, root / "analysis")
    assert summary["public_completed"] == summary["joint_exact_correct"] == 1
    assert summary == pilot.audit(root, root / "recheck")
    with pytest.raises(ValueError, match="never resend"):
        pilot.execute(root, profile)
    assert len(sent) == 2


@pytest.mark.parametrize("protocol", [flat, single, original])
def test_extended_budget_cannot_change_other_protocols(json_prepared, protocol):
    old, profile, _ = json_prepared
    target = old.parent / "forbidden-120"
    source = pilot.Path(pilot.validate(old)["source_root"])
    with pytest.raises(ValueError, match="requires JSON-only"):
        pilot.prepare(
            target,
            source,
            profile,
            source_protocol=protocol.VERSION,
            request_timeout=120,
        )
    assert not target.exists()


@pytest.mark.parametrize(
    "field,value",
    [
        ("request_timeout", 60),
        ("max_seconds", 180),
        ("max_calls", 3),
        ("case_seconds", 120),
        ("budget", "other"),
    ],
)
def test_rehashed_schedule_mutation_rejected_before_network(extended, field, value):
    root, _, _, _ = extended
    plan = pilot.read(root / "plan.json")
    if field == "case_seconds":
        plan["settings"]["max_seconds"] = value
    elif field == "budget":
        plan["diagnostic_budget"] = value
    else:
        plan["config"][field] = value
    pilot.atomic_json(root / "plan.json", plan)
    pilot.atomic_json(
        root / "prepared.json",
        {"plan_sha256": digest(root / "plan.json"), "api_calls": 0},
    )
    with pytest.raises(ValueError, match="schedule changed"):
        pilot.validate(root)
    assert not (root / "journal.sqlite3").exists()


def test_cli_requires_matching_explicit120_selection(extended, monkeypatch):
    root, _, profile, tasks = extended
    monkeypatch.setattr(cli.ProviderConfig, "from_env", lambda *args, **kwargs: profile)
    argv = ["stream", "execute", "--output", str(root), "--prompt-version", "json-only"]
    monkeypatch.setattr(sys, "argv", argv)
    with pytest.raises(ValueError, match="timeout differs"):
        cli.main()
    assert not (root / "journal.sqlite3").exists()
    sent = opener(monkeypatch, [successful(json.dumps(action(t))) for t in tasks[:2]])
    monkeypatch.setattr(sys, "argv", argv + ["--request-timeout", "120"])
    cli.main()
    assert (
        len(sent) == 2 and pilot.read(root / "collection.json")["status"] == "finished"
    )


def test_short_fenced_output_still_blocks_public_under120(extended, monkeypatch):
    root, _, profile, tasks = extended
    raw = "```json\n" + json.dumps(action(tasks[0])) + "\n```"
    sent = opener(monkeypatch, [successful(raw)])
    pilot.execute(root, profile)
    report = pilot.audit(root, root / "analysis")
    assert (
        len(sent) == 1
        and not report["smoke_gate_passed"]
        and report["public_cases_collected"] == 0
    )


def test_120_second_stream_heartbeat_cannot_reset_deadline(monkeypatch):
    ticks = [0]

    def clock():
        ticks[0] += 1
        return 0 if ticks[0] <= 10 else 121

    provider, _, trace, _ = client(monkeypatch, [b":keepalive\n\n"] * 100, clock=clock)
    with pytest.raises(ProviderError, match="TIMEOUT"):
        provider.complete([], timeout=120, max_output_tokens=4096)
    assert trace[-1]["error_code"] == "TIMEOUT"
    assert not any(e["event"] == "stream_complete" for e in trace)
