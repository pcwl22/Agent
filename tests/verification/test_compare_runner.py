import json

import pytest

from app.verification.agent import AgentConfig
from app.verification.baseline import RunConfig
from app.verification.compare_runner import compare
from app.verification.provider import Completion, ProviderError
from eval.contract_nli.compare_runs import compare as analyze_comparison
from eval.contract_nli.prepare import write_split


class Provider:
    def __init__(self, output, limited=False):
        self.output = output
        self.limited = limited
        self.calls = 0

    def complete(self, messages, **kwargs):
        assert (self.output / "protocol.json").exists()
        self.calls += 1
        if self.limited:
            raise ProviderError("HTTP_429", retryable=True)
        content = {"status": "needs_review", "reason": "Synthetic refusal."}
        if "Action JSON Schema" in messages[0]["content"]:
            content["kind"] = "final"
        return Completion(json.dumps(content), "fake", "id", "stop", {})


@pytest.mark.parametrize("limited", [False, True])
def test_protocol_precedes_calls_and_provider_abort_stops_other_strategies(
    dataset, tmp_path, limited
):
    inputs = tmp_path / "inputs.jsonl"
    inputs.write_text(
        "\n".join(t.model_dump_json() for t in dataset.inputs), encoding="utf-8"
    )
    output = tmp_path / "comparison"
    provider = Provider(output, limited=limited)
    summary = compare(
        inputs,
        output,
        provider=provider,
        public_provider={},
        config=RunConfig(concurrency=1, max_rate_limit_events=1),
        settings=AgentConfig(),
    )
    assert len(summary["runs"]) == (1 if limited else 3)
    assert len({r["selected_inputs_sha256"] for r in summary["runs"]}) == 1
    assert provider.calls == (1 if limited else 9)
    assert summary["unrun_modes"] == (["fixed", "agent"] if limited else [])
    assert summary["status"] == ("stopped" if limited else "finished")
    assert not (output / "gold.jsonl").exists()
    with pytest.raises(ValueError, match="exists"):
        compare(
            inputs,
            output,
            provider=provider,
            public_provider={},
            config=RunConfig(concurrency=1),
            settings=AgentConfig(),
        )


def test_comparison_analysis_checks_frozen_protocol(dataset, tmp_path):
    write_split(tmp_path, "dev", dataset)
    output = tmp_path / "experiment"
    compare(
        tmp_path / "dev/inputs.jsonl",
        output,
        provider=Provider(output),
        public_provider={},
        config=RunConfig(concurrency=1),
        settings=AgentConfig(),
    )
    report = analyze_comparison(tmp_path / "dev", output, tmp_path / "analysis")
    assert report["comparison_complete"] and report["cases"] == 3
    assert len(report["strategies"]) == 3
    assert (
        report["strategies"][1]["evidence_access"]["submitted_span_micro_recall"] == 1
    )
    with (output / "protocol.json").open("a") as stream:
        stream.write("\n")
    with pytest.raises(ValueError, match="protocol hash"):
        analyze_comparison(tmp_path / "dev", output, tmp_path / "bad")
