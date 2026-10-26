import json

import pytest

from app.verification.adjudication import AdjudicationConfig
from app.verification.baseline import RunConfig
from app.verification.cross_model_runner import compare_models
from app.verification.provider import Completion, ProviderError
from eval.contract_nli.analyze_models import analyze_models
from eval.contract_nli.prepare import write_split


class Provider:
    def __init__(self, abort=False):
        self.calls = 0
        self.abort = abort

    def complete(self, messages, **kwargs):
        self.calls += 1
        if self.abort:
            raise ProviderError("HTTP_429", retryable=True)
        system = messages[0]["content"]
        if '"Adjudication"' in system:
            action = {
                "kind": "adjudication",
                "candidate": "proposal",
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


def public(name):
    return {
        "endpoint": "https://example.test/v1/chat/completions",
        "requested_model": name,
        "site": 1,
    }


def run_pair(dataset, tmp_path, first, second):
    write_split(tmp_path, "data", dataset)
    return compare_models(
        tmp_path / "data/inputs.jsonl",
        tmp_path / "run",
        participants=[(first, public("alpha")), (second, public("beta"))],
        config=RunConfig(concurrency=1, max_rate_limit_events=1),
        settings=AdjudicationConfig(),
        cases=1,
    )


def test_models_share_profiles_and_cohort_but_have_separate_initials(dataset, tmp_path):
    a, b = Provider(), Provider()
    result = run_pair(dataset, tmp_path, a, b)
    assert result["status"] == "finished" and result["unrun_models"] == []
    assert a.calls == b.calls == 5
    report = analyze_models(tmp_path / "data", tmp_path / "run", tmp_path / "analysis")
    assert report["actual_model_calls"] == 10
    for model in report["results"].values():
        assert model["results"]["initial"]["summary"]["metrics"]["cases"] == 1
        hashes = [
            model["results"][arm]["transitions"][0]["initial_event_sha256"]
            for arm in ("self", "reviewer")
        ]
        assert hashes[0] == hashes[1]


def test_first_rate_limit_stops_later_arms_and_other_model(dataset, tmp_path):
    a, b = Provider(abort=True), Provider()
    result = run_pair(dataset, tmp_path, a, b)
    assert result["status"] == "stopped" and result["unrun_models"] == ["beta"]
    assert a.calls == 1 and b.calls == 0
    assert not (tmp_path / "run/model-2").exists()
    report = analyze_models(tmp_path / "data", tmp_path / "run", tmp_path / "analysis")
    assert report["actual_model_calls"] == 1 and report["unrun_models"] == ["beta"]
    assert report["results"]["alpha"]["unrun_modes"] == ["self", "reviewer"]


@pytest.mark.parametrize(
    "publics",
    [
        [public("same"), public("same")],
        [public("a"), {**public("b"), "endpoint": "https://different.test"}],
        [{**public("a"), "api_key": "never-record-me"}, public("b")],
        [public("only-one")],
    ],
)
def test_invalid_participants_fail_before_calls_or_output(dataset, tmp_path, publics):
    write_split(tmp_path, "data", dataset)
    providers = [Provider() for _ in publics]
    with pytest.raises(ValueError):
        compare_models(
            tmp_path / "data/inputs.jsonl",
            tmp_path / "run",
            participants=list(zip(providers, publics, strict=True)),
            config=RunConfig(concurrency=1),
            settings=AdjudicationConfig(),
            cases=1,
        )
    assert not (tmp_path / "run").exists()
    assert all(p.calls == 0 for p in providers)


def test_analysis_rejects_model_profile_drift(dataset, tmp_path):
    run_pair(dataset, tmp_path, Provider(), Provider())
    p = tmp_path / "run/model-2/protocol.json"
    record = json.loads(p.read_text())
    record["profiles"]["reviewer"]["settings"]["assessment"]["max_steps"] += 1
    p.write_text(json.dumps(record))
    with pytest.raises(ValueError, match="common frozen protocol"):
        analyze_models(tmp_path / "data", tmp_path / "run", tmp_path / "bad-analysis")


def test_analysis_does_not_allow_completed_status_to_hide_a_model_abort(
    dataset, tmp_path
):
    run_pair(dataset, tmp_path, Provider(), Provider(abort=True))
    path = tmp_path / "run/experiment.json"
    record = json.loads(path.read_text())
    assert record["status"] == "stopped" and not record["unrun_models"]
    record["status"] = "finished"
    path.write_text(json.dumps(record))
    with pytest.raises(ValueError, match="stop status"):
        analyze_models(tmp_path / "data", tmp_path / "run", tmp_path / "bad-analysis")


def test_analysis_rejects_cross_model_call_double_count(dataset, tmp_path):
    run_pair(dataset, tmp_path, Provider(), Provider())
    p = tmp_path / "run/experiment.json"
    record = json.loads(p.read_text())
    record["runs"][0]["actual_model_calls"] += 1
    p.write_text(json.dumps(record))
    with pytest.raises(ValueError, match="call accounting"):
        analyze_models(tmp_path / "data", tmp_path / "run", tmp_path / "bad-analysis")
