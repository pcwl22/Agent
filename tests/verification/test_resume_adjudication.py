import json
import shutil

import pytest

from app.verification.adjudication import AdjudicationConfig
from app.verification.adjudication_runner import compare_adjudication
from app.verification.baseline import RunConfig, digest
from app.verification.provider import Completion, ProviderError
from app.verification.resume_comparison import read_json, read_lines, write_json
from eval.contract_nli.analyze_adjudication import analyze_paired
from eval.contract_nli.prepare import write_split
from scripts.resume_adjudication import resume_initial


class Provider:
    def __init__(self, bad_first=False, abort=False):
        self.calls = 0
        self.bad_first = bad_first
        self.abort = abort

    def complete(self, messages, **kwargs):
        self.calls += 1
        if self.abort:
            raise ProviderError("HTTP_429", retryable=True)
        system = messages[0]["content"]
        if self.bad_first and self.calls == 1:
            action = {"kind": "invalid"}
        elif '"Adjudication"' in system:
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


@pytest.fixture
def interrupted(dataset, tmp_path):
    write_split(tmp_path, "data", dataset)
    inputs = tmp_path / "data/inputs.jsonl"
    finished = tmp_path / "finished"
    compare_adjudication(
        inputs,
        finished,
        provider=Provider(bad_first=True),
        public_provider={},
        config=RunConfig(concurrency=1, max_rate_limit_events=1),
        settings=AdjudicationConfig(),
        cases=None,
        document_ids=("1",),
        versions=("v5.1",),
        initial_version="v5",
    )
    source = tmp_path / "source"
    source.mkdir()
    shutil.copy2(finished / "protocol.json", source / "protocol.json")
    shutil.copytree(finished / "initial", source / "initial")
    for name in ("events.jsonl", "predictions.jsonl"):
        path = source / "initial" / name
        path.write_text(
            "\n".join(path.read_text(encoding="utf-8").splitlines()[:2]) + "\n",
            encoding="utf-8",
        )
    manifest = read_json(source / "initial/manifest.json")
    manifest["status"] = "running"
    write_json(source / "initial/manifest.json", manifest)
    write_json(
        source / "experiment.json",
        {
            "protocol_sha256": digest(source / "protocol.json"),
            "status": "running",
            "runs": [],
        },
    )
    return source, inputs, tmp_path / "recovered"


def test_recovery_preserves_failure_review_and_exact_shared_initial(interrupted):
    source, inputs, output = interrupted
    hashes = {
        p.relative_to(source): digest(p) for p in source.rglob("*") if p.is_file()
    }
    provider = Provider()
    result = resume_initial(
        source, inputs, output, provider=provider, public_provider={}
    )
    assert result["status"] == "finished" and provider.calls == 9
    assert read_lines(output / "initial/events.jsonl")[:2] == read_lines(
        source / "initial/events.jsonl"
    )
    assert hashes == {
        p.relative_to(source): digest(p) for p in source.rglob("*") if p.is_file()
    }
    plan = read_json(output / "recovery/plan.json")
    assert plan["unknown_prior_calls"] is None
    assert plan["unknown_case_allowance_reserved"]["calls"] == 10
    report = analyze_paired(inputs.parent, output, output.parent / "analysis")
    assert report["actual_model_calls"] == 11
    assert report["recovery_accounting"]["totals_are_recorded_lower_bounds"]
    assert report["results"]["initial"]["summary"]["runtime"]["usage"][
        "totals_are_recorded_lower_bounds"
    ]
    assert (
        report["results"]["self"]["transitions"][1]["initial_event_sha256"]
        == report["results"]["reviewer"]["transitions"][1]["initial_event_sha256"]
    )


def test_recovery_rate_limit_stops_new_branches(interrupted):
    source, inputs, output = interrupted
    provider = Provider(abort=True)
    result = resume_initial(
        source, inputs, output, provider=provider, public_provider={}
    )
    assert result["status"] == "stopped" and provider.calls == 1
    assert result["unrun_modes"] == ["self", "reviewer"]
    assert len(read_lines(output / "initial/events.jsonl")) == 3


def test_recovery_audit_rejects_supplement_tampering(interrupted):
    source, inputs, output = interrupted
    resume_initial(source, inputs, output, provider=Provider(), public_provider={})
    path = output / "recovery/supplement/events.jsonl"
    path.write_text(path.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="supplement artifact"):
        analyze_paired(inputs.parent, output, output.parent / "bad-analysis")


@pytest.mark.parametrize(
    "corruption", ["unpaired", "source_snapshot", "provider", "budget"]
)
def test_recovery_rejects_changed_inputs_or_insufficient_unknown_allowance(
    interrupted, corruption
):
    source, inputs, output = interrupted
    public = {}
    if corruption == "unpaired":
        (source / "initial/predictions.jsonl").write_text("", encoding="utf-8")
    elif corruption == "source_snapshot":
        (source / "initial/code/app/verification/agent.py").write_text(
            "changed", encoding="utf-8"
        )
    elif corruption == "provider":
        public = {"model": "different"}
    else:
        protocol = read_json(source / "protocol.json")
        protocol["config"]["max_calls"] = 3
        write_json(source / "protocol.json", protocol)
        receipt = read_json(source / "experiment.json")
        receipt["protocol_sha256"] = digest(source / "protocol.json")
        write_json(source / "experiment.json", receipt)
        manifest = read_json(source / "initial/manifest.json")
        manifest["config"] = protocol["config"]
        write_json(source / "initial/manifest.json", manifest)
    provider = Provider()
    with pytest.raises(ValueError):
        resume_initial(
            source, inputs, output, provider=provider, public_provider=public
        )
    assert provider.calls == 0 and not output.exists()
