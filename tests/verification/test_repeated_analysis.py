import json

import pytest

from app.verification.adjudication import AdjudicationConfig
from app.verification.adjudication_runner import compare_adjudication
from app.verification.baseline import RunConfig, digest
from app.verification.provider import Completion, ProviderError
from eval.contract_nli.analyze_repeated import aggregate_repeats, analyze_repeated
from eval.contract_nli.prepare import write_json, write_split


class Provider:
    def __init__(self, abort=False):
        self.abort = abort

    def complete(self, messages, **kwargs):
        if self.abort:
            raise ProviderError("HTTP_429", retryable=True)
        system = messages[0]["content"]
        if '"Adjudication"' in system:
            action = {
                "kind": "adjudication",
                "candidate": "review",
                "outcome": "needs_review",
                "reason": "Unresolved.",
            }
        elif '"Assessment"' in system:
            action = {
                "kind": "assessment",
                "proposal": {"outcome": "needs_review", "reason": "Unresolved."},
            }
        else:
            action = {"kind": "review", "reason": "Unresolved."}
        return Completion(
            json.dumps(action),
            "fake",
            "id",
            "stop",
            {"prompt_tokens": 10, "completion_tokens": 5},
        )


def experiment(dataset, tmp_path, abort_second=False):
    write_split(tmp_path, "data", dataset)
    root = tmp_path / "run"
    order = ["repeat-1", "repeat-2", "repeat-3"]
    record = {"status": "running", "runs": [], "unrun_repeats": order}
    for number, name in enumerate(order):
        result = compare_adjudication(
            tmp_path / "data/inputs.jsonl",
            root / name,
            provider=Provider(abort=abort_second and number == 1),
            public_provider={"model": "fake"},
            config=RunConfig(concurrency=1, max_rate_limit_events=1),
            settings=AdjudicationConfig(),
            cases=None,
            document_ids=("1",),
            versions=("v5.1",),
            initial_version="v5",
        )
        record["runs"].append(
            {
                "repeat": name,
                "status": result["status"],
                "experiment_sha256": digest(root / name / "experiment.json"),
                "actual_model_calls": sum(r["calls"] for r in result["runs"]),
            }
        )
        record["unrun_repeats"] = order[number + 1 :]
        if result["status"] != "finished":
            record["status"] = "stopped"
            break
    else:
        record["status"] = "finished"
    protocol = json.loads((root / "repeat-1/protocol.json").read_text())
    plan = {
        key: protocol[key]
        for key in (
            "document_ids",
            "case_ids",
            "profiles",
            "config",
            "provider",
            "inference_sources",
        )
    }
    plan.update(
        inputs_sha256=protocol["source_inputs_sha256"],
        repeats=3,
        order=order,
        limitations="Same three cases, not nine independent cases.",
    )
    write_json(root / "plan.json", plan)
    record["plan_sha256"] = digest(root / "plan.json")
    write_json(root / "experiment.json", record)
    return root, record


def test_repeated_analysis_keeps_unique_cases_and_charges_shared_initial_once(
    dataset, tmp_path
):
    root, _ = experiment(dataset, tmp_path)
    summary = analyze_repeated(tmp_path / "data", root, tmp_path / "analysis")
    assert summary["unique_cases"] == 3 and summary["planned_repeats"] == 3
    assert summary["actual_model_calls"] == 45 and not summary["unrun_repeats"]
    for row in summary["aggregate"].values():
        assert row["case_executions"] == 9 and row["observed_repeats"] == 3
        assert row["metrics"]["coverage"]["mean"] == 0
    assert summary["aggregate"]["self"]["usage"]["attempts"] == 18


def test_stopped_repeat_retains_denominator_and_does_not_fabricate_later_repeats(
    dataset, tmp_path
):
    root, _ = experiment(dataset, tmp_path, abort_second=True)
    summary = analyze_repeated(tmp_path / "data", root, tmp_path / "analysis")
    assert summary["unrun_repeats"] == ["repeat-3"]
    assert summary["actual_model_calls"] == 16
    assert summary["aggregate"]["initial"]["observed_repeats"] == 2
    assert summary["aggregate"]["self"]["observed_repeats"] == 1
    assert summary["aggregate"]["initial"]["usage"]["unknown_usage_attempts"] == 1
    assert summary["aggregate"]["initial"]["usage"]["reported_prompt_tokens"] == 30
    assert (
        summary["results"]["repeat-2"]["results"]["initial"]["summary"]["metrics"][
            "cases"
        ]
        == 3
    )


@pytest.mark.parametrize("change", ["skip", "hide_abort", "calls", "profile"])
def test_repeated_analysis_rejects_inconsistent_coverage_accounting_or_profiles(
    dataset, tmp_path, change
):
    root, record = experiment(dataset, tmp_path, abort_second=change == "hide_abort")
    if change == "skip":
        record["runs"].pop(1)
    elif change == "hide_abort":
        record["status"] = "finished"
    elif change == "calls":
        record["runs"][0]["actual_model_calls"] += 3
    else:
        path = root / "repeat-2/protocol.json"
        protocol = json.loads(path.read_text())
        protocol["profiles"]["reviewer"]["settings"]["assessment"]["max_steps"] += 1
        write_json(path, protocol)
    write_json(root / "experiment.json", record)
    with pytest.raises(ValueError):
        analyze_repeated(tmp_path / "data", root, tmp_path / "analysis")


def test_aggregate_reports_repeat_values_and_unknown_usage_separately():
    results = {}
    for i, value in enumerate((0.2, 0.8)):
        results[str(i)] = {
            "results": {
                "initial": {
                    "summary": {
                        "metrics": {
                            "cases": 3,
                            **{
                                k: value
                                for k in (
                                    "macro_f1",
                                    "accuracy",
                                    "coverage",
                                    "joint_exact_accuracy",
                                )
                            },
                        },
                        "runtime": {
                            "usage": {
                                "attempts": 3,
                                "known_usage_attempts": 2,
                                "unknown_usage_attempts": 1,
                                "reported_prompt_tokens": 10,
                                "reported_completion_tokens": 5,
                            }
                        },
                    }
                }
            }
        }
    row = aggregate_repeats(results)["initial"]
    assert row["metrics"]["macro_f1"] == {
        "values": [0.2, 0.8],
        "mean": 0.5,
        "min": 0.2,
        "max": 0.8,
    }
    assert row["usage"]["unknown_usage_attempts"] == 2
    for result in results.values():
        usage = result["results"]["initial"]["summary"]["runtime"]["usage"]
        usage.update(
            reported_prompt_tokens=None,
            reported_completion_tokens=None,
            known_usage_attempts=0,
            unknown_usage_attempts=3,
        )
    row = aggregate_repeats(results)["initial"]
    assert row["usage"]["reported_prompt_tokens"] is None
    assert row["usage"]["unknown_usage_attempts"] == 6
