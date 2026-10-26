"""New prompt actual wire, strict rejection and legacy protocol separation."""

import json
import sys
from dataclasses import replace

import pytest
from test_flat_citation_pilot import factory, prepared
from test_flat_citations import action
from test_glm_single_source_pilot import glm_prepared
from test_streaming_diagnostic import opener
from test_streaming_provider import successful

from app.verification import single_source as single
from app.verification import single_stream as original
from app.verification import single_stream_json as version
from app.verification.agent import AgentConfig
from app.verification.baseline import Budget, RunConfig
from app.verification.provider import ProviderError
from scripts import run_flat_citation_pilot as pilot
from scripts import run_streaming_diagnostic as cli

__all__ = ["glm_prepared", "prepared"]


@pytest.fixture
def json_prepared(glm_prepared):
    old, _, source, profile, _, tasks = glm_prepared
    root = old.parent / "stream-json"
    plan = pilot.prepare(root, source, profile, source_protocol=version.VERSION)
    previous = pilot.read(old / "plan.json")
    assert plan["inputs_sha256"] == previous["inputs_sha256"]
    assert (
        plan["provider"]["transport"]["local_schema_sha256"]
        == previous["provider"]["transport"]["local_schema_sha256"]
    )
    assert (
        plan["provider"]["transport"]["prompt_sha256"]
        != previous["provider"]["transport"]["prompt_sha256"]
    )
    return root, profile, tasks


def test_actual_sse_default_client_changes_only_system_prompt_and_audits(
    json_prepared, monkeypatch
):
    root, profile, tasks = json_prepared
    plan = pilot.validate(root)
    sent = opener(monkeypatch, [successful(json.dumps(action(t))) for t in tasks[:2]])
    # Gold may only be read by the later evaluator, never during inference.
    read_bytes = pilot.Path.read_bytes
    with monkeypatch.context() as guard:

        def no_gold(path):
            assert path.name != "gold.jsonl"
            return read_bytes(path)

        guard.setattr(pilot.Path, "read_bytes", no_gold)
        pilot.execute(root, profile)
    config = replace(RunConfig(**plan["config"]), min_request_interval=0)
    settings = AgentConfig.model_validate(plan["settings"])
    for request, task in zip(sent, tasks[:2], strict=True):
        captured = []
        provider = factory([action(task)], captured)(
            profile, lambda e: None, {"type": "json_object"}
        )
        single.execute_initial(
            task, provider, config, Budget(config), settings=settings
        )
        assert captured[0][-1]["role"] == "assistant"
        assert request["messages"][1:] == captured[0][1:-1]
        assert (
            request["messages"][0]["content"]
            == captured[0][0]["content"] + version.FORMAT_RULES
        )
        assert request["stream"] is True and request["response_format"] == {
            "type": "json_object"
        }
        views = [
            json.loads(m["content"])["controller_source_view"]
            for m in request["messages"]
            if m["role"] == "user"
            and "controller_source_view" in json.loads(m["content"])
        ]
        assert len(views) == 1 and views[0]["contract_text"] == task.text
    report = pilot.audit(root, root / "analysis")
    assert report["public_completed"] == report["joint_exact_correct"] == 1
    assert report["source_protocol"] == version.VERSION
    assert report == pilot.audit(root, root / "recheck")
    with pytest.raises(ValueError, match="never resend"):
        pilot.execute(root, profile)
    assert len(sent) == 2


@pytest.mark.parametrize("shape", ["fenced", "wrapper", "unknown_field"])
def test_invalid_short_output_remains_failed_with_no_repair(
    json_prepared, monkeypatch, shape
):
    root, profile, tasks = json_prepared
    value = action(tasks[0])
    raw = (
        "```json\n" + json.dumps(value) + "\n```"
        if shape == "fenced"
        else json.dumps(
            {"answer": value} if shape == "wrapper" else {**value, "extra": True}
        )
    )
    sent = opener(monkeypatch, [successful(raw)])
    state = pilot.execute(root, profile)
    assert len(sent) == 1 and state["reason"] == "SHORT_PROTOCOL_GATE_FAILED"
    with pilot.sqlite3.connect(root / "journal.sqlite3") as db:
        receipt = json.loads(db.execute("SELECT receipt FROM requests").fetchone()[0])
    assert receipt["completion"]["content"] == raw
    report = pilot.audit(root, root / "analysis")
    assert not report["smoke_gate_passed"] and report["public_cases_collected"] == 0
    assert report["metrics"]["status_counts"] == {"missing": 6}


def test_valid_json_still_rejects_invented_contract_quote(json_prepared, monkeypatch):
    root, profile, tasks = json_prepared
    bad = action(tasks[1])
    bad["citations"][0]["quote"] = "invented source"
    opener(
        monkeypatch,
        [successful(json.dumps(action(tasks[0]))), successful(json.dumps(bad))],
    )
    pilot.execute(root, profile)
    report = pilot.audit(root, root / "analysis")
    assert report["public_completed"] == 0
    assert (
        pilot.read(root / "analysis/requests.json")[1]["decision"]["reason"]
        == "INVALID_FINAL_DECISION"
    )


def test_provider_rejects_other_prompt_before_network(json_prepared):
    _, profile, _ = json_prepared
    sent = []
    client = version.FlatCitationProvider(profile, factory=factory([], sent))
    with pytest.raises(ProviderError, match="UNKNOWN_ACTION_PROTOCOL"):
        client.complete(
            [{"role": "system", "content": original.system()}],
            timeout=60,
            max_output_tokens=4096,
        )
    assert sent == []


def test_cli_wrong_prompt_version_cannot_start(json_prepared, monkeypatch):
    root, profile, _ = json_prepared
    monkeypatch.setattr(cli.ProviderConfig, "from_env", lambda *args, **kwargs: profile)
    monkeypatch.setattr(sys, "argv", ["stream", "execute", "--output", str(root)])
    with pytest.raises(ValueError, match="selected prompt differs"):
        cli.main()
    assert not (root / "journal.sqlite3").exists()


def test_cli_json_only_selection_executes_frozen_version(json_prepared, monkeypatch):
    root, profile, tasks = json_prepared
    sent = opener(monkeypatch, [successful(json.dumps(action(t))) for t in tasks[:2]])
    monkeypatch.setattr(cli.ProviderConfig, "from_env", lambda *args, **kwargs: profile)
    monkeypatch.setattr(
        sys,
        "argv",
        ["stream", "execute", "--output", str(root), "--prompt-version", "json-only"],
    )
    cli.main()
    assert (
        len(sent) == 2 and pilot.read(root / "collection.json")["status"] == "finished"
    )
