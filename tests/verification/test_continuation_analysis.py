import json
import shutil

import pytest

from app.verification.adjudication import AdjudicationConfig
from app.verification.adjudication_runner import compare_adjudication
from app.verification.baseline import RunConfig, digest
from app.verification.provider import Completion, ProviderError
from app.verification.resume_comparison import read_json, write_json
from eval.contract_nli.analyze_continuation import analyze_continuation
from eval.contract_nli.prepare import write_split


class Provider:
    def complete(self, messages, **kwargs):
        system = messages[0]["content"]
        if '"Adjudication"' in system:
            a = {
                "kind": "adjudication",
                "candidate": "review",
                "outcome": "needs_review",
                "reason": "Unresolved.",
            }
        elif '"Assessment"' in system:
            a = {
                "kind": "assessment",
                "proposal": {"outcome": "needs_review", "reason": "Unresolved."},
            }
        else:
            a = {"kind": "review", "reason": "Unresolved."}
        return Completion(
            json.dumps(a),
            "fake",
            "id",
            "stop",
            {"prompt_tokens": 10, "completion_tokens": 5},
        )


@pytest.fixture
def tail(dataset, tmp_path):
    write_split(tmp_path, "data", dataset)
    source, root = tmp_path / "source", tmp_path / "tail"
    records = []
    for name in ("repeat-1", "repeat-2", "repeat-3"):
        dest = (source if name == "repeat-1" else root) / name
        result = compare_adjudication(
            tmp_path / "data/inputs.jsonl",
            dest,
            provider=Provider(),
            public_provider={},
            config=RunConfig(concurrency=1, max_rate_limit_events=1, rate_limit_cooldown=0),
            settings=AdjudicationConfig(),
            cases=None,
            document_ids=("1",),
            versions=("v5.1",),
            initial_version="v5",
        )
        if name != "repeat-1":
            records.append(
                {
                    "repeat": name,
                    "status": "finished",
                    "experiment_sha256": digest(dest / "experiment.json"),
                    "actual_model_calls": sum(r["calls"] for r in result["runs"]),
                }
            )
    path = source / "repeat-1/reviewer/events.jsonl"
    path.write_text(
        path.read_text(encoding="utf-8").splitlines()[0] + "\n", encoding="utf-8"
    )
    protocol = read_json(root / "repeat-2/protocol.json")
    plan = {
        k: protocol[k]
        for k in (
            "profiles",
            "config",
            "provider",
            "inference_sources",
            "case_ids",
            "document_ids",
        )
    }
    plan.update(
        inputs_sha256=protocol["source_inputs_sha256"],
        order=["repeat-1", "repeat-2", "repeat-3"],
        repeats=3,
        limitations="Fixture",
    )
    write_json(root / "plan.json", plan)
    continuation = {
        "source": str(source),
        "source_hashes": {
            p.relative_to(source).as_posix(): digest(p)
            for p in source.rglob("*")
            if p.is_file()
        },
        "original_plan_sha256": digest(root / "plan.json"),
        "archived_repeats": ["repeat-1"],
        "remaining_repeats": ["repeat-2", "repeat-3"],
        "first_repeat_counts": {"initial": 3, "self": 3, "reviewer": 1},
        "archived_known_model_calls_lower_bound": 11,
        "limitations": "Interrupted fixture",
    }
    write_json(root / "continuation.json", continuation)
    write_json(
        root / "experiment.json",
        {
            "plan_sha256": digest(root / "plan.json"),
            "continuation_sha256": digest(root / "continuation.json"),
            "status": "finished",
            "runs": records,
            "unrun_repeats": [],
        },
    )
    return tmp_path / "data", root, tmp_path / "analysis"


def test_tail_never_claims_three_completed_repeats_or_counts_archive_as_new(tail):
    result = analyze_continuation(*tail)
    assert result["original_plan_fully_completed"] is False
    assert result["finished_repeats"] == ["repeat-2", "repeat-3"]
    assert result["unique_cases"] == 3
    assert result["actual_model_calls"] == 30
    assert result["project_recorded_calls_lower_bound"] == 41
    assert result["aggregate"]["self"]["case_executions"] == 6


def test_stopped_tail_keeps_diagnostics_but_has_no_complete_repeat_aggregate(tail):
    class LimitedProvider(Provider):
        calls = 0

        def complete(self, messages, **kwargs):
            self.calls += 1
            if self.calls == 6:
                raise ProviderError("HTTP_429", retryable=True)
            return super().complete(messages, **kwargs)

    dataset, original, output = tail
    root = original.parent / "stopped-tail"
    directory = root / "repeat-2"
    child = compare_adjudication(
        dataset / "inputs.jsonl",
        directory,
        provider=LimitedProvider(),
        public_provider={},
        config=RunConfig(concurrency=1, max_rate_limit_events=1, rate_limit_cooldown=0),
        settings=AdjudicationConfig(),
        cases=None,
        document_ids=("1",),
        versions=("v5.1",),
        initial_version="v5",
    )
    for name in ("plan.json", "continuation.json"):
        shutil.copy2(original / name, root / name)
    write_json(
        root / "experiment.json",
        {
            "plan_sha256": digest(root / "plan.json"),
            "continuation_sha256": digest(root / "continuation.json"),
            "status": "stopped",
            "runs": [{
                "repeat": "repeat-2",
                "status": "stopped",
                "experiment_sha256": digest(directory / "experiment.json"),
                "actual_model_calls": sum(r["calls"] for r in child["runs"]),
            }],
            "unrun_repeats": ["repeat-3"],
        },
    )
    result = analyze_continuation(dataset, root, output)
    assert result["finished_repeats"] == []
    assert result["incomplete_repeats"] == ["repeat-2"]
    assert result["unrun_repeats"] == ["repeat-3"]
    assert result["aggregate"] == {}
    assert result["actual_model_calls"] == 6
    assert result["results"]["repeat-2"]["unrun_modes"] == ["reviewer"]


@pytest.mark.parametrize("change", ["source", "order", "calls", "archive_calls"])
def test_tail_rejects_changed_archive_or_repeat_accounting(tail, change):
    _, root, _ = tail
    if change == "source":
        source = read_json(root / "continuation.json")["source"]
        from pathlib import Path

        (Path(source) / "repeat-1/reviewer/events.jsonl").write_text(
            "", encoding="utf-8"
        )
    elif change == "archive_calls":
        plan = read_json(root / "continuation.json")
        plan["archived_known_model_calls_lower_bound"] += 1
        write_json(root / "continuation.json", plan)
        record = read_json(root / "experiment.json")
        record["continuation_sha256"] = digest(root / "continuation.json")
        write_json(root / "experiment.json", record)
    else:
        record = read_json(root / "experiment.json")
        if change == "order":
            record["runs"].reverse()
        else:
            record["runs"][0]["actual_model_calls"] += 1
        write_json(root / "experiment.json", record)
    with pytest.raises(ValueError):
        analyze_continuation(*tail)
