"""Finite larger output budget; same messages, strict truncation/timeout gates."""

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
from test_streaming_low import low_prepared
from test_streaming_provider import chunk, event, successful

from app.verification import single_stream_json as original
from app.verification import single_stream_low as low
from app.verification import streaming_provider as transport
from app.verification.baseline import digest
from scripts import run_flat_citation_pilot as pilot
from scripts import run_streaming_diagnostic as cli

__all__ = ["extended", "glm_prepared", "json_prepared", "low_prepared", "prepared"]


@pytest.fixture
def output_prepared(low_prepared):
    old, _, profile, tasks = low_prepared
    previous = pilot.validate(old)
    root = old.parent / "stream-8192"
    plan = pilot.prepare(
        root,
        pilot.Path(previous["source_root"]),
        profile,
        source_protocol=low.VERSION,
        request_timeout=120,
        max_output_tokens=8192,
    )
    assert all(
        plan[k] == previous[k]
        for k in (
            "provider",
            "source_protocol",
            "settings",
            "inputs_sha256",
            "planned_case_ids",
            "diagnostic_budget",
        )
    )
    assert {k: v for k, v in plan["config"].items() if k != "max_output_tokens"} == {
        k: v for k, v in previous["config"].items() if k != "max_output_tokens"
    }
    assert plan["output_budget"] == pilot.OUTPUT_BUDGET
    return root, old, profile, tasks


def test_actual_client_only_changes_max_tokens_and_replays_strictly(
    output_prepared, monkeypatch
):
    root, old, profile, tasks = output_prepared
    sent = opener(monkeypatch, [successful(json.dumps(action(t))) for t in tasks[:2]])
    pilot.execute(root, profile)
    baseline = opener(
        monkeypatch, [successful(json.dumps(action(t))) for t in tasks[:2]]
    )
    pilot.execute(old, profile)
    assert len(sent) == len(baseline) == 2
    assert sent == [{**request, "max_tokens": 8192} for request in baseline]
    assert all(request["max_tokens"] == 4096 for request in baseline)
    with pilot.sqlite3.connect(root / "journal.sqlite3") as db:
        assert all(
            119 <= r[0] <= 120 for r in db.execute("SELECT timeout FROM requests")
        )
    summary = pilot.audit(root, root / "analysis")
    assert summary["public_completed"] == summary["joint_exact_correct"] == 1
    assert summary == pilot.audit(root, root / "recheck")
    with pytest.raises(ValueError, match="never resend"):
        pilot.execute(root, profile)


@pytest.mark.parametrize(
    "field,value",
    [
        ("max_output_tokens", 4096),
        ("max_output_tokens", 16384),
        ("output_budget", "other"),
    ],
)
def test_rehashed_output_budget_mutation_rejected(output_prepared, field, value):
    root, _, _, _ = output_prepared
    plan = pilot.read(root / "plan.json")
    if field == "output_budget":
        plan[field] = value
    else:
        plan["config"][field] = value
    pilot.atomic_json(root / "plan.json", plan)
    pilot.atomic_json(
        root / "prepared.json",
        {"plan_sha256": digest(root / "plan.json"), "api_calls": 0},
    )
    with pytest.raises(ValueError, match="output budget changed"):
        pilot.validate(root)
    assert not (root / "journal.sqlite3").exists()


def test_8192_cannot_change_non_low_protocol(extended):
    old, _, profile, _ = extended
    root = old.parent / "non-low-8192"
    with pytest.raises(ValueError, match="requires low streaming"):
        pilot.prepare(
            root,
            pilot.Path(pilot.validate(old)["source_root"]),
            profile,
            source_protocol=original.VERSION,
            request_timeout=120,
            max_output_tokens=8192,
        )
    assert not root.exists()


def test_length_finish_remains_failure_even_for_valid_complete_json(
    output_prepared, monkeypatch
):
    root, _, profile, tasks = output_prepared
    raw = json.dumps(action(tasks[0]))
    frames = [event(chunk(raw, finish="length")), event("[DONE]")]
    sent = opener(monkeypatch, [frames])
    pilot.execute(root, profile)
    summary = pilot.audit(root, root / "analysis")
    assert (
        len(sent) == 1
        and not summary["smoke_gate_passed"]
        and summary["public_cases_collected"] == 0
    )
    with pilot.sqlite3.connect(root / "journal.sqlite3") as db:
        receipt = json.loads(db.execute("SELECT receipt FROM requests").fetchone()[0])
    assert receipt["completion"]["content"] == raw
    assert (
        pilot.read(root / "analysis/requests.json")[0]["decision"]["reason"]
        == "OUTPUT_NOT_COMPLETE"
    )


def test_public_timeout_no_retry_or_partial_scoring(output_prepared, monkeypatch):
    root, _, profile, tasks = output_prepared
    sent = opener(
        monkeypatch,
        [
            successful(json.dumps(action(tasks[0]))),
            [event(chunk(reasoning_content="private thinking")), TimeoutError()],
        ],
    )
    pilot.execute(root, profile)
    summary = pilot.audit(root, root / "analysis")
    assert len(sent) == 2 and summary["public_completed"] == 0
    assert summary["metrics"]["status_counts"] == {"failed": 1, "missing": 5}
    assert all(
        b"private thinking" not in p.read_bytes()
        for p in root.rglob("*")
        if p.is_file()
    )


def test_http400_for_larger_limit_stops_without_fallback(output_prepared, monkeypatch):
    root, _, profile, _ = output_prepared
    sent = []

    def open_request(request, timeout):
        sent.append(json.loads(request.data))
        raise HTTPError(
            profile.endpoint,
            400,
            "Bad Request",
            {},
            io.BytesIO(b"private limit rejection"),
        )

    monkeypatch.setattr(
        transport, "build_opener", lambda *args: SimpleNamespace(open=open_request)
    )
    state = pilot.execute(root, profile)
    assert (
        state["reason"] == "HTTP_400"
        and len(sent) == 1
        and sent[0]["max_tokens"] == 8192
    )
    pilot.audit(root, root / "analysis")
    assert all(
        b"private limit rejection" not in p.read_bytes()
        for p in root.rglob("*")
        if p.is_file()
    )


def test_cli_requires_explicit_matching_output_limit(output_prepared, monkeypatch):
    root, _, profile, tasks = output_prepared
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
        "--reasoning-effort",
        "low",
    ]
    monkeypatch.setattr(sys, "argv", argv)
    with pytest.raises(ValueError, match="output limit differs"):
        cli.main()
    assert not (root / "journal.sqlite3").exists()
    sent = opener(monkeypatch, [successful(json.dumps(action(t))) for t in tasks[:2]])
    monkeypatch.setattr(sys, "argv", argv + ["--max-output-tokens", "8192"])
    cli.main()
    assert len(sent) == 2 and all(r["max_tokens"] == 8192 for r in sent)


def test_cli_invalid8192_combination_rejected_before_profile(tmp_path, monkeypatch):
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
            "json-only",
            "--request-timeout",
            "120",
            "--max-output-tokens",
            "8192",
        ],
    )
    with pytest.raises(ValueError, match="8192-output requires"):
        cli.main()
    assert not (tmp_path / "unused").exists()
