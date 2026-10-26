import json
import shutil

import pytest

from app.verification.agent import AgentConfig
from app.verification.baseline import RunConfig, digest
from app.verification.compare_runner import compare
from app.verification.provider import Completion, ProviderError
from app.verification.resume_comparison import read_json, resume, write_json
from eval.contract_nli.compare_runs import compare as analyze_comparison
from eval.contract_nli.prepare import write_split


class Provider:
    def __init__(self, limited=False):
        self.calls = 0
        self.limited = limited

    def complete(self, messages, **kwargs):
        self.calls += 1
        if self.limited:
            raise ProviderError("HTTP_429", retryable=True)
        raw = {"status": "needs_review", "reason": "Synthetic review."}
        if "Action JSON Schema" in messages[0]["content"]:
            raw["kind"] = "final"
        return Completion(
            json.dumps(raw),
            "fake",
            "id",
            "stop",
            {"prompt_tokens": 5, "completion_tokens": 2},
        )


@pytest.fixture
def interrupted(dataset, tmp_path):
    write_split(tmp_path, "dev", dataset)
    finished = tmp_path / "finished"
    compare(
        tmp_path / "dev/inputs.jsonl",
        finished,
        provider=Provider(),
        public_provider={},
        config=RunConfig(concurrency=1, max_rate_limit_events=1),
        settings=AgentConfig(),
    )
    source = tmp_path / "source"
    source.mkdir()
    shutil.copyfile(finished / "protocol.json", source / "protocol.json")
    for mode in ("full", "fixed"):
        shutil.copytree(finished / mode, source / mode)
    for name in ("events.jsonl", "predictions.jsonl"):
        lines = (source / "fixed" / name).read_text(encoding="utf-8").splitlines()[:2]
        (source / "fixed" / name).write_text("\n".join(lines) + "\n", encoding="utf-8")
    manifest = read_json(source / "fixed/manifest.json")
    manifest["status"] = "running"
    write_json(source / "fixed/manifest.json", manifest)
    receipt = read_json(finished / "experiment.json")
    receipt.update(status="running", runs=receipt["runs"][:1])
    write_json(source / "experiment.json", receipt)
    write_json(
        source / "interruption.json",
        {
            "status": "interrupted",
            "interrupted_mode": "fixed",
            "fixed_events_sha256": digest(source / "fixed/events.jsonl"),
        },
    )
    return source, tmp_path / "dev/inputs.jsonl", tmp_path / "recovered"


def test_resume_reuses_refusals_and_full_run_without_rewriting_source(interrupted):
    source, inputs, output = interrupted
    before = {
        p.relative_to(source): digest(p) for p in source.rglob("*") if p.is_file()
    }
    provider = Provider()
    result = resume(source, inputs, output, provider=provider, public_provider={})
    assert result["status"] == "finished" and provider.calls == 4
    assert before == {
        p.relative_to(source): digest(p) for p in source.rglob("*") if p.is_file()
    }
    assert (output / "full/manifest.json").read_bytes() == (
        source / "full/manifest.json"
    ).read_bytes()
    plan = read_json(output / "recovery/plan.json")
    assert len(plan["reused_case_ids"]) == 2 and len(plan["pending_case_ids"]) == 1
    assert plan["unknown_prior_calls"] is None
    manifest = read_json(output / "fixed/manifest.json")
    assert (
        manifest["calls"] == 3 and manifest["recovery"]["unknown_prior_usage"] is None
    )
    report = analyze_comparison(inputs.parent, output, output.parent / "analysis")
    assert report["comparison_complete"]
    usage = report["strategies"][1]["scoring"]["runtime"]["usage"]
    assert usage["totals_are_recorded_lower_bounds"]
    assert usage["unrecorded_prior_attempts"] is None
    with pytest.raises(ValueError, match="exists"):
        resume(source, inputs, output, provider=provider, public_provider={})
    path = output / "recovery/supplement/events.jsonl"
    path.write_bytes(path.read_bytes() + b"\n")
    with pytest.raises(ValueError, match="supplement artifact hash"):
        analyze_comparison(inputs.parent, output, output.parent / "tampered-analysis")


@pytest.mark.parametrize(
    "damage",
    [
        "provider",
        "event_hash",
        "unpaired",
        "duplicate",
        "profile",
        "source_code",
        "nested",
    ],
)
def test_recovery_preflight_rejects_drift_before_any_request(interrupted, damage):
    source, inputs, output = interrupted
    provider = Provider()
    public = {}
    if damage == "provider":
        public = {"requested_model": "changed"}
    elif damage == "nested":
        path = source / "experiment.json"
        receipt = read_json(path)
        receipt["recovery_plan_sha256"] = "0" * 64
        write_json(path, receipt)
    elif damage in {"event_hash", "duplicate"}:
        path = source / "fixed/events.jsonl"
        lines = path.read_text(encoding="utf-8").splitlines()
        path.write_text("\n".join(lines + [lines[0]]) + "\n", encoding="utf-8")
        if damage == "duplicate":
            interruption = read_json(source / "interruption.json")
            interruption["fixed_events_sha256"] = digest(path)
            write_json(source / "interruption.json", interruption)
    elif damage == "unpaired":
        (source / "fixed/predictions.jsonl").write_text("", encoding="utf-8")
    elif damage == "profile":
        path = source / "fixed/manifest.json"
        manifest = read_json(path)
        manifest["execution_profile"]["prompt_sha256"] = "0" * 64
        write_json(path, manifest)
    else:
        (source / "fixed/code/app/verification/agent.py").write_text(
            "# changed", encoding="utf-8"
        )
    with pytest.raises(ValueError):
        resume(source, inputs, output, provider=provider, public_provider=public)
    assert provider.calls == 0 and not output.exists()


def test_recovery_429_stops_agent_group(interrupted):
    source, inputs, output = interrupted
    provider = Provider(limited=True)
    result = resume(source, inputs, output, provider=provider, public_provider={})
    assert result["status"] == "stopped" and result["unrun_modes"] == ["agent"]
    assert provider.calls == 1 and not (output / "agent").exists()


def test_multiple_unrecorded_cases_each_reserve_unknown_work(interrupted):
    source, inputs, output = interrupted
    for name in ("events.jsonl", "predictions.jsonl"):
        path = source / "fixed" / name
        lines = path.read_text(encoding="utf-8").splitlines()[:1]
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    marker = read_json(source / "interruption.json")
    marker["fixed_events_sha256"] = digest(source / "fixed/events.jsonl")
    write_json(source / "interruption.json", marker)
    resume(source, inputs, output, provider=Provider(), public_provider={})
    plan = read_json(output / "recovery/plan.json")
    assert plan["unknown_case_allowance_reserved"]["cases"] == 2
    assert plan["unknown_case_allowance_reserved"]["calls"] == 20
    assert plan["remaining_global_budget"]["max_calls"] == 1200 - 1 - 20
