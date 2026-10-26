"""Length-only cohort, fixed seven-call SSE collection and independent audit."""

import hashlib
import json
import sys
from itertools import count
from pathlib import Path

import pytest
from test_direct_action_chain import fast_budget, pilot_dataset
from test_flat_citations import action
from test_streaming_diagnostic import opener
from test_streaming_provider import successful

from app.verification import numbered_source, short_cohort
from app.verification.baseline import digest, read_inputs
from app.verification.provider import ProviderConfig
from scripts import run_flat_citation_pilot as pilot
from scripts import run_scoped_fulltext_pilot as baseline
from scripts import run_short_numbered_baseline as cli


@pytest.fixture
def dataset(tmp_path):
    path, long = pilot_dataset(tmp_path, count=6)
    tasks = list(long)
    for doc, length in (("14", 6000), ("15", 1500), ("39", 5000), ("40", 1000)):
        text = long[0].text[:length]
        for hypothesis in ("1", "10", "11"):
            tasks.append(
                long[0].model_copy(
                    update={
                        "case_id": f"public:{doc}:{hypothesis}",
                        "document_id": doc,
                        "hypothesis_id": hypothesis,
                        "text": text,
                        "document_sha256": hashlib.sha256(text.encode()).hexdigest(),
                    }
                )
            )
    (path / "inputs.jsonl").write_text(
        "".join(t.model_dump_json() + "\n" for t in tasks), encoding="utf-8"
    )
    (path / "gold.jsonl").write_text(
        "".join(
            json.dumps(
                {
                    "case_id": t.case_id,
                    "document_id": t.document_id,
                    "hypothesis_id": t.hypothesis_id,
                    "split": "dev",
                    "label": "Entailment",
                    "evidence_span_ids": [0],
                }
            )
            + "\n"
            for t in tasks
        ),
        encoding="utf-8",
    )
    pilot.atomic_json(
        path / "manifest.json",
        {
            "split": "dev",
            "inputs_sha256": digest(path / "inputs.jsonl"),
            "gold_sha256": digest(path / "gold.jsonl"),
        },
    )
    return path


def no_gold(guard):
    original = Path.open

    def checked(path, *args, **kwargs):
        assert path.name != "gold.jsonl", "collector opened gold"
        return original(path, *args, **kwargs)

    guard.setattr(Path, "open", checked)


@pytest.fixture
def prepared(dataset, tmp_path, monkeypatch):
    profile = ProviderConfig(
        "https://site2.example/v1/chat/completions", "glm-5.3", "private-short-key", 2
    )
    source, root, record = (
        tmp_path / "source",
        tmp_path / "short",
        tmp_path / "selection.json",
    )
    fast_budget(monkeypatch)
    clock = count(2000000000, 10)

    def tick(self):
        value = next(clock)
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO meta VALUES ('clock', ?)", (str(value),)
            )
        return value

    monkeypatch.setattr(pilot.RequestJournal, "tick", tick)
    with monkeypatch.context() as guard:
        no_gold(guard)
        tasks, inventory = short_cohort.select(dataset)
        pilot.atomic_json(
            record,
            {
                "status": "proposed_not_executed",
                "api_calls": 0,
                "gold_opened": False,
                "dataset": str(dataset.resolve()),
                "dataset_inputs_sha256": digest(dataset / "inputs.jsonl"),
                "selection": short_cohort.RULES,
                "inventory": inventory,
                "cases": short_cohort.descriptors(tasks),
                "proposed_model": profile.model,
                "proposed_protocol": numbered_source.VERSION,
                "proposed_budgets": short_cohort.BUDGETS,
            },
        )
        baseline.catalog(
            source,
            {2: profile},
            lambda p, **kw: {
                **baseline.identity(p),
                "status": "ok",
                "error_code": None,
                "models": ["glm-5.3"],
            },
        )
        baseline.prepare(source, dataset, {2: profile})
        pilot.prepare(
            root,
            source,
            profile,
            source_protocol=numbered_source.VERSION,
            request_timeout=120,
            max_output_tokens=8192,
            short_cohort_record=record,
        )
    return root, source, profile, [pilot.smoke_task(), *tasks], record


def test_length_boundary_input_order_and_first_hypotheses_without_gold(
    dataset, monkeypatch
):
    with monkeypatch.context() as guard:
        no_gold(guard)
        tasks, inventory = short_cohort.select(dataset)
    assert [(t.document_id, t.hypothesis_id) for t in tasks] == [
        (doc, h) for doc in ("14", "15", "39") for h in ("1", "10")
    ]
    assert len(tasks[0].text) == 6000
    assert inventory == {"input_documents": 5, "eligible_documents": 4}


@pytest.mark.parametrize(
    "mutation", ["too_few", "first_has_one", "source_inconsistent"]
)
def test_selection_rejects_incomplete_or_inconsistent_sources(dataset, mutation):
    tasks = read_inputs(dataset / "inputs.jsonl")
    if mutation == "too_few":
        tasks = [t for t in tasks if t.document_id not in {"39", "40"}]
    elif mutation == "first_has_one":
        tasks = [t for t in tasks if t.document_id != "14" or t.hypothesis_id == "1"]
    else:
        pos = next(i for i, t in enumerate(tasks) if t.document_id == "14")
        text = tasks[pos].text + "x"
        tasks[pos] = tasks[pos].model_copy(
            update={
                "text": text,
                "document_sha256": hashlib.sha256(text.encode()).hexdigest(),
            }
        )
    (dataset / "inputs.jsonl").write_text(
        "".join(t.model_dump_json() + "\n" for t in tasks), encoding="utf-8"
    )
    with pytest.raises(ValueError):
        short_cohort.select(dataset)


def test_actual_seven_sse_requests_gold_closed_then_three_documents_audited_twice(
    prepared, monkeypatch
):
    root, _, profile, tasks, _ = prepared
    plan = pilot.validate(root, current=True)
    assert (
        plan["planned_case_ids"] == plan["case_ids"]
        and plan["config"]["max_calls"] == 7
    )
    assert plan["config"]["max_seconds"] == 1200
    sent = opener(monkeypatch, [successful(json.dumps(action(t))) for t in tasks])
    with monkeypatch.context() as guard:
        no_gold(guard)
        state = pilot.execute(root, profile)
    assert state["status"] == "finished" and len(sent) == 7
    for request, task in zip(sent, tasks, strict=True):
        assert request["max_tokens"] == 8192 and request["reasoning_effort"] == "low"
        assert request["stream"] is True
        view = json.loads(request["messages"][2]["content"])["controller_source_view"]
        assert "".join(p["text"] for p in view["segments"]) == task.text
    summary = pilot.audit(root, root / "analysis")
    assert (
        summary["public_completed"]
        == summary["label_correct"]
        == summary["joint_exact_correct"]
        == 6
    )
    assert summary["metrics"]["documents"] == 3
    assert (
        summary["role_comparison_gate_passed"]
        and not summary["role_effect_evaluation_available"]
    )
    assert summary == pilot.audit(root, root / "recheck")
    with pytest.raises(ValueError, match="never resend"):
        pilot.execute(root, profile)
    assert len(sent) == 7


def test_failed_smoke_blocks_all_six_without_salvaging_fenced_output(
    prepared, monkeypatch
):
    root, _, profile, tasks, _ = prepared
    sent = opener(
        monkeypatch, [successful("```json\n" + json.dumps(action(tasks[0])) + "\n```")]
    )
    pilot.execute(root, profile)
    summary = pilot.audit(root, root / "analysis")
    assert len(sent) == 1 and not summary["role_comparison_gate_passed"]
    assert summary["planned_public_cases"] == 6 and summary["metrics"][
        "status_counts"
    ] == {"missing": 6}


def test_three_service_errors_stop_with_six_case_denominator(prepared, monkeypatch):
    root, _, profile, tasks, _ = prepared
    sent = opener(
        monkeypatch, [successful(json.dumps(action(tasks[0]))), *[[TimeoutError()]] * 3]
    )
    pilot.execute(root, profile)
    summary = pilot.audit(root, root / "analysis")
    assert len(sent) == 4 and summary["status"] == "stopped"
    assert summary["public_cases_collected"] == 3 and summary["metrics"][
        "status_counts"
    ] == {"failed": 3, "missing": 3}
    assert not summary["role_comparison_gate_passed"]


def test_source_invalid_answer_remains_failure_in_complete_batch(prepared, monkeypatch):
    root, _, profile, tasks, _ = prepared
    answers = [action(t) for t in tasks]
    answers[2]["citations"][0]["quote"] = "invented evidence"
    sent = opener(monkeypatch, [successful(json.dumps(a)) for a in answers])
    pilot.execute(root, profile)
    summary = pilot.audit(root, root / "analysis")
    assert len(sent) == 7 and summary["public_completed"] == 5
    assert summary["metrics"]["status_counts"] == {"completed": 5, "failed": 1}
    assert not summary["role_comparison_gate_passed"]


@pytest.mark.parametrize(
    "mutation",
    [
        "selection",
        "cases",
        "proposed_budgets",
        "proposed_model",
        "dataset_inputs_sha256",
    ],
)
def test_rehashed_selection_tampering_rejected_before_dispatch(prepared, mutation):
    root, _, profile, _, path = prepared
    record = pilot.read(path)
    if mutation == "selection":
        record[mutation]["max_document_characters"] = 6100
    elif mutation == "cases":
        record[mutation].reverse()
    elif mutation == "proposed_budgets":
        record[mutation]["max_inference_calls"] = 8
    else:
        record[mutation] = "changed"
    pilot.atomic_json(path, record)
    plan = pilot.read(root / "plan.json")
    plan["short_cohort_record_sha256"] = digest(path)
    pilot.atomic_json(root / "plan.json", plan)
    pilot.atomic_json(
        root / "prepared.json",
        {"plan_sha256": digest(root / "plan.json"), "api_calls": 0},
    )
    with pytest.raises(ValueError):
        pilot.execute(root, profile)
    assert not (root / "journal.sqlite3").exists()


@pytest.mark.parametrize(
    "mutation",
    [
        "schedule",
        "calls",
        "batch",
        "interval",
        "concurrency",
        "attempts",
        "source_hash",
    ],
)
def test_rehashed_schedule_tampering_rejected_before_dispatch(prepared, mutation):
    root, _, profile, _, _ = prepared
    plan = pilot.read(root / "plan.json")
    if mutation == "schedule":
        plan["planned_case_ids"] = plan["case_ids"][:2]
    elif mutation == "source_hash":
        plan["short_cohort_record_sha256"] = "0" * 64
    else:
        key, value = {
            "calls": ("max_calls", 8),
            "batch": ("max_seconds", 1300),
            "interval": ("min_request_interval", 0),
            "concurrency": ("concurrency", 2),
            "attempts": ("max_attempts", 2),
        }[mutation]
        plan["config"][key] = value
    pilot.atomic_json(root / "plan.json", plan)
    pilot.atomic_json(
        root / "prepared.json",
        {"plan_sha256": digest(root / "plan.json"), "api_calls": 0},
    )
    with pytest.raises(ValueError):
        pilot.execute(root, profile)
    assert not (root / "journal.sqlite3").exists()


def test_old_diagnostic_schedule_stays_two_calls_and_short_cli_rejects(
    prepared, monkeypatch
):
    root, source, profile, _, _ = prepared
    old = root.parent / "diagnostic"
    plan = pilot.prepare(
        old,
        source,
        profile,
        source_protocol=numbered_source.VERSION,
        request_timeout=120,
        max_output_tokens=8192,
    )
    assert plan["config"]["max_calls"] == 2 and plan["config"]["max_seconds"] == 300
    assert len(plan["planned_case_ids"]) == 2 and "cohort_protocol" not in plan
    monkeypatch.setattr(sys, "argv", ["short", "execute", "--output", str(old)])
    monkeypatch.setattr(
        cli.ProviderConfig,
        "from_env",
        lambda *a, **k: pytest.fail("profile must not load"),
    )
    with pytest.raises(ValueError, match="not a short"):
        cli.main()
    assert not (old / "journal.sqlite3").exists()


def test_unknown_interrupt_retains_inflight_and_forbids_resend(prepared, monkeypatch):
    root, _, profile, _, _ = prepared
    sent = opener(monkeypatch, [[KeyboardInterrupt()]])
    with pytest.raises(KeyboardInterrupt):
        pilot.execute(root, profile)
    with pytest.raises(ValueError, match="never resend"):
        pilot.execute(root, profile)
    assert (
        len(sent) == 1
        and pilot.read(root / "collection.json")["accounting"]["unknown_inflight"] == 1
    )
