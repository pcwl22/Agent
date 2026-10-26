import json

import pytest

from app.verification.baseline import RunConfig, run
from app.verification.provider import Completion, ProviderError
from eval.contract_nli.analyze_run import analyze
from eval.contract_nli.prepare import write_split


class Provider:
    def __init__(self, failure=False):
        self.failure = failure

    def complete(self, _messages, **_kwargs):
        if self.failure:
            raise ProviderError("HTTP_401")
        return Completion(
            json.dumps(
                {
                    "status": "completed",
                    "label": "NotMentioned",
                    "evidence_span_ids": [],
                    "reason": "synthetic",
                }
            ),
            "fake-snapshot",
            "fake-id",
            "stop",
            {"prompt_tokens": 100, "completion_tokens": 20},
        )


def test_analysis_connects_only_selected_cohort_and_sums_usage(tmp_path, dataset):
    write_split(tmp_path, "dev", dataset)
    run_dir = tmp_path / "run"
    run(
        tmp_path / "dev/inputs.jsonl",
        run_dir,
        provider=Provider(),
        public_provider={},
        config=RunConfig(),
    )
    summary = analyze(tmp_path / "dev", run_dir, tmp_path / "analysis")
    assert summary["model_quality_evaluation_available"]
    assert summary["metrics"]["accuracy"] == pytest.approx(1 / 3)
    assert summary["runtime"]["usage"]["reported_prompt_tokens"] == 300
    assert summary["runtime"]["usage"]["reported_completion_tokens"] == 60
    assert summary["runtime"]["response_models"] == {"fake-snapshot": 3}
    with (run_dir / "inputs.jsonl").open("a") as stream:
        stream.write("\n")
    with pytest.raises(ValueError, match="hash mismatch"):
        analyze(tmp_path / "dev", run_dir, tmp_path / "tampered")


def test_auth_failure_is_not_presented_as_model_quality(tmp_path, dataset):
    write_split(tmp_path, "dev", dataset)
    run_dir = tmp_path / "run"
    result = run(
        tmp_path / "dev/inputs.jsonl",
        run_dir,
        provider=Provider(failure=True),
        public_provider={},
        config=RunConfig(concurrency=1),
    )
    assert result["outcome"] == "failed"
    summary = analyze(tmp_path / "dev", run_dir, tmp_path / "analysis")
    assert not summary["model_quality_evaluation_available"]
    assert summary["runtime"]["usage"]["reported_prompt_tokens"] is None
    assert summary["error_categories"] == {"not_completed": 3}
