"""Candidate evidence must not leak into its governed evaluation gate."""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone

from app.services.real_sample_labels import real_sample_label_fingerprint


def _candidate(example: str):
    from app.schemas import RuleCandidateItem
    from app.services import dlp

    return RuleCandidateItem(
        candidate_id="cand-isolation",
        rule_id="R-PATTERN-PAYMENT-CYCLE",
        title="isolation",
        action="narrow",
        priority="medium",
        recommendation="exclude leaked evidence",
        examples=[example],
        example_fingerprints=[dlp.fingerprint_text(example)],
        source_refs=["report:rpt-training:finding:f-1"],
        created_at=datetime.now(timezone.utc).isoformat(),
    )


def _sample(sample_id: str, text: str, **extra):
    sample = {
        "sample_id": sample_id,
        "name": sample_id,
        "source_label": "feedback:confirmed",
        "redacted_text": text,
        "expected_rule_ids": ["R-PATTERN-PAYMENT-CYCLE"],
        "must_not_hit": [],
        "split": "validation",
        "label_provenance": {
            "policy": "complete",
            "status": "verified",
            "source": "manual",
            "derived_from_prediction": False,
            "label_fingerprint": real_sample_label_fingerprint(
                text, ["R-PATTERN-PAYMENT-CYCLE"], []
            ),
            "labeled_by": "maker-1",
            "labeled_at": "2026-07-10T00:00:00+00:00",
            "verified_by": "curator-1",
            "verified_at": "2026-07-10T00:00:00+00:00",
        },
        "created_at": "2026-07-10T00:00:00+00:00",
        **extra,
    }
    return sample


def test_isolated_dataset_excludes_candidate_overlap_and_unverified_samples():
    from app.services import dlp
    from app.services.iterations import _build_isolated_evaluation_dataset

    training = "甲方应在收到发票后120日内付款。"
    disjoint = "乙方应在收到验收证明后75日内获得付款。"
    candidate = _candidate(training)
    candidate.example_fingerprints = []  # Legacy candidates must derive identity from examples.
    samples = [
        _sample(
            "fingerprint-overlap",
            training,
            example_fingerprints=[dlp.fingerprint_text(training)],
            source_refs=["report:other:finding:other"],
        ),
        _sample(
            "source-overlap",
            "付款时间为90日。",
            example_fingerprints=[dlp.fingerprint_text("付款时间为90日。")],
            source_refs=["report:rpt-training:finding:f-1"],
        ),
        _sample("unverified", "双方应在合理期限内结算。"),
        _sample(
            "verified-disjoint",
            disjoint,
            example_fingerprints=[dlp.fingerprint_text(disjoint)],
            source_refs=["report:rpt-holdout:finding:f-9"],
        ),
    ]

    cases, identity = _build_isolated_evaluation_dataset(candidate, samples)
    reversed_cases, reversed_identity = _build_isolated_evaluation_dataset(
        candidate,
        list(reversed(samples)),
    )

    assert len(cases) == 46
    assert cases[-1]["sample_id"] == "verified-disjoint"
    assert identity["counts"] == {
        "builtin_included": 45,
        "real_observed": 4,
        "real_included": 1,
        "real_excluded": 3,
        "total_included": 46,
    }
    assert identity["excluded_by_reason"] == {
        "candidate_fingerprint_overlap": 1,
        "candidate_source_ref_overlap": 1,
        "unverified_provenance": 1,
    }
    assert identity["dataset_root_sha256"] == reversed_identity["dataset_root_sha256"]
    assert identity["real_sample_root_sha256"] == reversed_identity["real_sample_root_sha256"]
    assert [case.get("sample_id") for case in cases] == [
        case.get("sample_id") for case in reversed_cases
    ]
    changed_samples = deepcopy(samples)
    changed_samples[-1]["must_not_hit"] = ["R-PATTERN-PENALTY-RATE-DAILY"]
    changed_samples[-1]["label_provenance"]["label_fingerprint"] = (
        real_sample_label_fingerprint(
            changed_samples[-1]["redacted_text"],
            changed_samples[-1]["expected_rule_ids"],
            changed_samples[-1]["must_not_hit"],
        )
    )
    _changed_cases, changed_identity = _build_isolated_evaluation_dataset(
        candidate,
        changed_samples,
    )
    assert changed_identity["real_sample_root_sha256"] != identity["real_sample_root_sha256"]
    assert changed_identity["dataset_root_sha256"] != identity["dataset_root_sha256"]


def test_isolated_dataset_rejects_non_evaluation_or_unverified_labels():
    from app.services import dlp
    from app.services.iterations import _build_isolated_evaluation_dataset

    candidate = _candidate("甲方应在120日内付款。")
    text = "乙方应在验收后75日内获得付款。"
    fingerprint = dlp.fingerprint_text(text)
    samples = [
        _sample("train", text, example_fingerprints=[fingerprint], split="train"),
        _sample(
            "provisional",
            text + "A",
            example_fingerprints=[dlp.fingerprint_text(text + "A")],
            label_provenance={
                "policy": "partial",
                "status": "provisional",
                "source": "manual",
                "derived_from_prediction": False,
            },
        ),
        _sample(
            "prediction-derived",
            text + "B",
            example_fingerprints=[dlp.fingerprint_text(text + "B")],
            label_provenance={
                "policy": "complete",
                "status": "verified",
                "source": "feedback",
                "derived_from_prediction": True,
                "verified_by": "invalid",
                "verified_at": "2026-07-10T00:00:00+00:00",
            },
        ),
    ]

    cases, identity = _build_isolated_evaluation_dataset(candidate, samples)

    assert len(cases) == 45
    assert identity["excluded_by_reason"] == {
        "non_evaluation_split": 1,
        "prediction_derived_labels": 1,
        "unverified_labels": 1,
    }


class _IterationStore:
    def __init__(self, snapshot, candidate, samples):
        self.state = dict(deepcopy(snapshot), revision=1, active_version_id=None)
        self.candidate = candidate.model_dump()
        self.samples = samples
        self.run = None
        self.events = []

    def list_rule_candidates(self, _status):
        return [self.candidate]

    def get_rule_runtime_state(self):
        return deepcopy(self.state)

    def create_iteration_run(self, run):
        self.run = deepcopy(run)
        return deepcopy(run)

    def get_iteration_run(self, _iteration_id):
        return deepcopy(self.run)

    def update_iteration_run_if_status(self, _iteration_id, expected_status, updates):
        if self.run["status"] != expected_status:
            return None
        self.run.update(deepcopy(updates))
        return deepcopy(self.run)

    def add_iteration_event(self, _iteration_id, event_type, detail):
        self.events.append({"event_type": event_type, "detail": deepcopy(detail)})

    def list_real_samples(self):
        return deepcopy(self.samples)

    def promote_iteration_and_candidate(self, *_args, **_kwargs):
        raise AssertionError("blocked iteration must not promote")


def test_filtered_case_count_drives_minimum_cases_gate_and_artifact_identity(monkeypatch):
    from app import evaluation
    from app.agent import ContractReviewAgent
    from app.services import dlp
    from app.services.iterations import start_iteration

    agent = ContractReviewAgent()
    training = "甲方应在收到发票后120日内付款。"
    candidate = _candidate(training)
    samples = [
        _sample(
            "leaked",
            training,
            example_fingerprints=[dlp.fingerprint_text(training)],
            source_refs=["report:rpt-training:finding:f-1"],
        ),
        _sample("unknown", "甲方应在60日内付款。"),
    ]
    store = _IterationStore(agent.rule_engine.snapshot(), candidate, samples)
    original_cases = evaluation.synthetic_eval_cases()
    monkeypatch.setattr(evaluation, "synthetic_eval_cases", lambda: deepcopy(original_cases[:39]))

    run = start_iteration(
        candidate.candidate_id,
        mode="manual",
        policy=None,
        agent=agent,
        store=store,
    )

    identity = run["artifacts"]["evaluation_artifact"]["dataset_identity"]
    minimum_gate = next(
        gate for gate in run["result"]["quality_gate"]["gates"]
        if gate["name"] == "minimum_cases"
    )
    assert run["status"] == "blocked"
    assert minimum_gate == {
        "name": "minimum_cases",
        "observed": 39,
        "threshold": 40,
        "passed": False,
    }
    assert identity["counts"]["real_included"] == 0
    assert identity["counts"]["real_excluded"] == 2
    assert run["result"]["evaluation_dataset_sha256"] == identity["dataset_root_sha256"]
    assert run["result"]["dataset_identity"] == identity
    public_identity = run["result"]["dataset_identity"]
    serialized_identity = str(public_identity)
    assert training not in serialized_identity
    assert "report:training-source" not in serialized_identity
