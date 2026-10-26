"""Reproducible offline controller/recovery demonstration; never calls an API."""

import argparse
import json
from pathlib import Path
from unittest.mock import patch

from app.verification.adjudication import AdjudicationConfig
from app.verification.baseline import RunConfig, digest
from app.verification.durable_runner import run_durable
from app.verification.provider import Completion, ProviderError
from app.verification.request_journal import RequestJournal
from eval.contract_nli.analyze_durable import analyze_durable
from eval.contract_nli.dataset import parse_split
from eval.contract_nli.prepare import write_json, write_split


def synthetic_dataset():
    return parse_split(
        {
            "labels": {
                "h1": {"hypothesis": "Disclosure to staff is allowed."},
                "h2": {"hypothesis": "Disclosure to anyone is allowed."},
                "h3": {"hypothesis": "The fee is ten dollars."},
            },
            "documents": [
                {
                    "id": 1,
                    "file_name": "synthetic.txt",
                    "document_type": "synthetic",
                    "url": "https://example.test/synthetic",
                    "text": "Staff may read. Others may not.",
                    "spans": [[0, 15], [16, 31]],
                    "annotation_sets": [
                        {
                            "annotations": {
                                "h1": {"choice": "Entailment", "spans": [0]},
                                "h2": {"choice": "Contradiction", "spans": [1]},
                                "h3": {"choice": "NotMentioned", "spans": []},
                            }
                        }
                    ],
                }
            ],
        },
        "dev",
    )


class SyntheticProvider:
    """Always proposes the same answer, including two deliberate semantic errors."""

    def __init__(self, failure=None):
        self.calls, self.failure = 0, failure

    def complete(self, messages, **kwargs):
        self.calls += 1
        if self.failure == "unknown" and self.calls == 1:
            raise KeyboardInterrupt
        if self.calls == 7 and self.failure in {"timeout", "rate_limit"}:
            raise ProviderError(
                "TIMEOUT" if self.failure == "timeout" else "HTTP_429",
                retryable=False,
            )
        prompt = messages[0]["content"]
        answer = {
            "outcome": "Entailment",
            "citations": [{"span_id": 0, "quote": "Staff may read."}],
            "reason": "Synthetic answer; not a semantic evaluator.",
        }
        if '"Adjudication"' in prompt:
            action = {
                "kind": "adjudication",
                "candidate": "initial",
                "outcome": "Entailment",
                "reason": "Keep synthetic draft.",
            }
        elif '"Assessment"' in prompt:
            action = {"kind": "assessment", "proposal": answer}
        elif not any(m["role"] == "assistant" for m in messages):
            action = {
                "kind": "tool",
                "request": {"operation": "read_document", "length": 8000},
            }
        else:
            action = {"kind": "decision", "answer": answer}
        return Completion(
            json.dumps(action),
            "synthetic",
            "synthetic-receipt",
            "stop",
            {"prompt_tokens": 10, "completion_tokens": 5},
        )


def smoke(output):
    if output.exists():
        raise ValueError("choose a new demonstration directory")
    output.mkdir(parents=True)
    write_split(output, "dataset", synthetic_dataset())
    results = {}
    for scenario in (
        "strict",
        "consistent",
        "timeout",
        "replay",
        "rate_limit",
        "unknown",
    ):
        root = output / scenario
        provider = SyntheticProvider(scenario)
        arguments = {
            "inputs": output / "dataset/inputs.jsonl",
            "output": root,
            "provider": provider,
            "public_provider": {"kind": "synthetic", "network": False},
            "config": RunConfig(concurrency=1, max_attempts=1, max_rate_limit_events=1),
            "settings": AdjudicationConfig(),
            "document_ids": ("1",),
            "controller": "strict" if scenario == "strict" else "reliable",
        }
        if scenario == "replay":
            original = RequestJournal.save_event

            def before_case_commit(journal, arm, case_id, event, original=original):
                if arm == "self":
                    raise KeyboardInterrupt
                return original(journal, arm, case_id, event)

            with patch.object(RequestJournal, "save_event", before_case_commit):
                try:
                    run_durable(**arguments)
                except KeyboardInterrupt:
                    pass
                else:
                    raise AssertionError("crash point not reached")
            interrupted = analyze_durable(
                output / "dataset", root, output / "replay-before-analysis"
            )
            assert provider.calls == 7 and interrupted["scored_arms"] == []
            result = run_durable(**arguments, resume=True)
        elif scenario == "unknown":
            try:
                run_durable(**arguments)
            except KeyboardInterrupt:
                pass
            else:
                raise AssertionError("unknown request crash point not reached")
            result = run_durable(**arguments, resume=True)
            assert result["status"] == "blocked" and provider.calls == 1
        else:
            result = run_durable(**arguments)
        report = analyze_durable(
            output / "dataset", root, output / (scenario + "-analysis")
        )
        expected = {
            "strict": 18,
            "consistent": 12,
            "timeout": 12,
            "replay": 12,
            "rate_limit": 7,
            "unknown": 0,
        }[scenario]
        assert report["accounting"]["recorded_requests"] == expected
        assert report["receipt_only_requests_without_terminal_trace"] == 0
        if scenario not in {"rate_limit", "unknown"}:
            assert report["paired_comparison_complete"]
        if scenario == "timeout":
            arm = report["results"]["self"]
            assert arm["metrics"]["accuracy"] == 0
            assert arm["delivery_metrics"]["status_counts"]["provisional"] == 1
            assert (
                arm["delivery_metrics"]["selected_quality_including_provisional"][
                    "accuracy"
                ]
                == 1 / 3
            )
        results[scenario] = {
            "provider_invocations_including_unknown": provider.calls,
            "audit_path": str(
                (output / (scenario + "-analysis/summary.json")).resolve()
            ),
            "audit_sha256": digest(output / (scenario + "-analysis/summary.json")),
            "audit": report,
        }
    summary = {
        "schema_version": "reliable-controller-offline-smoke/v1",
        "synthetic_only": True,
        "real_api_calls": 0,
        "source_sha256": digest(Path(__file__)),
        "results": results,
        "limitations": [
            "Deterministic synthetic provider; deliberately wrong answers demonstrate that mechanical consistency does not prove semantic truth.",
            "Mock request difference 18 versus 12 is a routing check, not real token, price, latency or model quality improvement.",
            "Provisional draft preservation is separate from strict results and is not collaborative error correction.",
        ],
    }
    write_json(output / "summary.json", summary)
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = smoke(args.output)
    print(
        json.dumps(
            {"real_api_calls": 0, "scenarios": list(result["results"])}, indent=2
        )
    )
