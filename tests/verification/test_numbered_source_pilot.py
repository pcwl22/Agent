"""Actual numbered-source SSE pilot, fixed budget, gate and independent replay."""

import json
import sys

import pytest
from test_flat_citation_pilot import prepared
from test_flat_citations import action
from test_glm_single_source_pilot import glm_prepared
from test_streaming_120 import extended
from test_streaming_8192 import output_prepared
from test_streaming_diagnostic import opener
from test_streaming_json import json_prepared
from test_streaming_low import low_prepared
from test_streaming_provider import successful

from app.verification import numbered_source as numbered
from scripts import run_flat_citation_pilot as pilot
from scripts import run_streaming_diagnostic as cli

__all__ = [
    "extended",
    "glm_prepared",
    "json_prepared",
    "low_prepared",
    "output_prepared",
    "prepared",
]


@pytest.fixture
def numbered_prepared(output_prepared):
    old, _, profile, tasks = output_prepared
    previous = pilot.validate(old)
    root = old.parent / "numbered"
    plan = pilot.prepare(
        root,
        pilot.Path(previous["source_root"]),
        profile,
        source_protocol=numbered.VERSION,
        request_timeout=120,
        max_output_tokens=8192,
    )
    assert all(
        plan[k] == previous[k]
        for k in (
            "inputs_sha256",
            "case_ids",
            "planned_case_ids",
            "config",
            "settings",
            "diagnostic_budget",
            "output_budget",
        )
    )
    assert (
        plan["provider"]["transport"]["body_options"]
        == previous["provider"]["transport"]["body_options"]
    )
    assert (
        plan["provider"]["transport"]["local_schema_sha256"]
        == previous["provider"]["transport"]["local_schema_sha256"]
    )
    return root, old, profile, tasks


def test_actual_sse_source_reconstructs_and_only_presentation_changes(
    numbered_prepared, monkeypatch
):
    root, old, profile, tasks = numbered_prepared
    sent = opener(monkeypatch, [successful(json.dumps(action(t))) for t in tasks[:2]])
    pilot.execute(root, profile)
    baseline = opener(
        monkeypatch, [successful(json.dumps(action(t))) for t in tasks[:2]]
    )
    pilot.execute(old, profile)
    for current, previous, task in zip(sent, baseline, tasks[:2], strict=True):
        assert {k: v for k, v in current.items() if k != "messages"} == {
            k: v for k, v in previous.items() if k != "messages"
        }
        assert (
            current["messages"][1] == previous["messages"][1]
            and current["messages"][-1] == previous["messages"][-1]
        )
        payloads = [
            json.loads(m["content"]) for m in current["messages"] if m["role"] == "user"
        ]
        view = next(
            p["controller_source_view"]
            for p in payloads
            if "controller_source_view" in p
        )
        assert "".join(p["text"] for p in view["segments"]) == task.text
        assert (
            len(sent) == 2
            and current["max_tokens"] == 8192
            and current["reasoning_effort"] == "low"
        )
    summary = pilot.audit(root, root / "analysis")
    assert summary["public_completed"] == summary["joint_exact_correct"] == 1
    assert summary == pilot.audit(root, root / "recheck")
    with pytest.raises(ValueError, match="never resend"):
        pilot.execute(root, profile)


def test_short_failure_blocks_contract(numbered_prepared, monkeypatch):
    root, _, profile, tasks = numbered_prepared
    sent = opener(
        monkeypatch, [successful("```json\n" + json.dumps(action(tasks[0])) + "\n```")]
    )
    pilot.execute(root, profile)
    summary = pilot.audit(root, root / "analysis")
    assert (
        len(sent) == 1
        and not summary["smoke_gate_passed"]
        and summary["public_cases_collected"] == 0
    )


def test_numbered_source_never_salvages_bad_quote(numbered_prepared, monkeypatch):
    root, _, profile, tasks = numbered_prepared
    bad = action(tasks[1])
    bad["citations"][0]["quote"] = "invented source"
    opener(
        monkeypatch,
        [successful(json.dumps(action(tasks[0]))), successful(json.dumps(bad))],
    )
    pilot.execute(root, profile)
    summary = pilot.audit(root, root / "analysis")
    assert summary["public_completed"] == 0 and summary["metrics"]["status_counts"] == {
        "failed": 1,
        "missing": 5,
    }


def test_cli_source_view_mismatch_blocked_before_dispatch(
    numbered_prepared, monkeypatch
):
    root, _, profile, tasks = numbered_prepared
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
        "--max-output-tokens",
        "8192",
    ]
    monkeypatch.setattr(sys, "argv", argv)
    with pytest.raises(ValueError, match="prompt differs"):
        cli.main()
    assert not (root / "journal.sqlite3").exists()
    sent = opener(monkeypatch, [successful(json.dumps(action(t))) for t in tasks[:2]])
    monkeypatch.setattr(sys, "argv", argv + ["--source-view", "numbered"])
    cli.main()
    assert len(sent) == 2


def test_numbered_source_requires_existing120_and8192_budget(output_prepared):
    old, _, profile, _ = output_prepared
    root = old.parent / "invalid-numbered"
    with pytest.raises(ValueError, match="requires8192"):
        pilot.prepare(
            root,
            pilot.Path(pilot.validate(old)["source_root"]),
            profile,
            source_protocol=numbered.VERSION,
            request_timeout=120,
        )
    assert not root.exists()


def test_invalid_cli_source_combination_does_not_load_profile(tmp_path, monkeypatch):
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
            "--source-view",
            "numbered",
        ],
    )
    with pytest.raises(ValueError, match="numbered source requires"):
        cli.main()
