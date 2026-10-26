import copy
import hashlib
import json

import pytest
from pydantic import ValidationError

from app.verification import bound_adjudication as v5
from app.verification.adjudication import (
    AdjudicationConfig,
    adjudication_profile,
    execute_adjudicated,
)
from app.verification.adjudication_runner import compare_adjudication
from app.verification.agent import AgentConfig, execute_agent
from app.verification.baseline import Budget, RunConfig
from app.verification.models import VerificationDecision
from app.verification.provider import Completion
from app.verification.source_view import citation_spans, tool_payload, validate_view
from app.verification.tools import DocumentTools
from eval.contract_nli.analyze_adjudication import analyze_paired, validate_branch
from eval.contract_nli.prepare import write_split
from eval.contract_nli.retrieval_audit import trace_coverage


class Provider:
    def __init__(self, *actions):
        self.actions = list(actions)
        self.prompts = []

    def complete(self, messages, **kwargs):
        self.prompts.append(copy.deepcopy(messages))
        return Completion(
            json.dumps(self.actions.pop(0)),
            "fake",
            "id",
            "stop",
            {"prompt_tokens": 10, "completion_tokens": 5},
        )


READ = {"kind": "tool", "request": {"operation": "read_document", "length": 8000}}


def supported(citations=None):
    return {
        "outcome": "Entailment",
        "citations": citations
        if citations is not None
        else [{"span_id": 0, "quote": "Staff may read."}],
        "reason": "Mock source-bound candidate.",
    }


def absence():
    return {
        "outcome": "NotMentioned",
        "checked_span_ids": [0, 1],
        "reason": "No provision.",
    }


def judge(candidate="proposal", outcome="Entailment"):
    return {
        "kind": "adjudication",
        "candidate": candidate,
        "outcome": outcome,
        "reason": "Selected this exact outcome.",
    }


def seed(task, review=False):
    config = RunConfig()
    answer = (
        {"kind": "review", "reason": "Unresolved."}
        if review
        else {
            "kind": "decision",
            "label": "Entailment",
            "evidence_span_ids": [0],
            "reason": "Source.",
        }
    )
    return execute_agent(
        task,
        Provider(READ, answer),
        config,
        Budget(config),
        settings=AgentConfig(),
        policy="v4",
    )


def branch(task, initial, provider, mode="reviewer", version="v5"):
    config = RunConfig()
    event = execute_adjudicated(
        task,
        provider,
        config,
        Budget(config),
        settings=AdjudicationConfig(),
        mode=mode,
        initial=initial,
        version=version,
    )
    validate_branch(task, event, initial, AgentConfig().tools, version)
    return event


def test_source_mapping_does_not_expand_a_partial_read(dataset):
    task = dataset.inputs[0]
    session = DocumentTools(task)
    partial = session.execute({"operation": "read_document", "length": 20}).model_dump(
        mode="json"
    )
    view = citation_spans(task, partial)
    assert [s["span_id"] for s in view] == [0]
    assert view[0]["text"] == "Staff may read."
    assert "Others may not." not in json.dumps(tool_payload(task, partial, True))
    full = session.execute(READ["request"]).model_dump(mode="json")
    assert [s["span_id"] for s in citation_spans(task, full)] == [0, 1]
    assert tool_payload(task, full) == {"tool_result": full}


@pytest.mark.parametrize(
    "field,value", [("text", "invented"), ("span_id", 99), ("start", 7)]
)
def test_source_mapping_tampering_is_rejected(dataset, field, value):
    task = dataset.inputs[0]
    raw = DocumentTools(task).execute(READ["request"]).model_dump(mode="json")
    payload = tool_payload(task, raw, True)
    payload["citation_view"]["spans"][0][field] = value
    with pytest.raises(ValueError):
        validate_view(task, payload)


@pytest.mark.parametrize("mode", ["self", "reviewer"])
@pytest.mark.parametrize("version", ["v5", "v5.1"])
def test_bound_quote_and_view_survive_continuation_replay(dataset, mode, version):
    task = dataset.inputs[0]
    provider = Provider({"kind": "assessment", "proposal": supported()}, judge())
    event = branch(task, seed(task), provider, mode, version)
    assert event["adjudication_completed"] and event["decision"][
        "evidence_span_ids"
    ] == [0]
    assert event["model_calls"] == 2
    for prompt in provider.prompts:
        views = [
            json.loads(m["content"])
            for m in prompt
            if m["role"] == "user" and "tool_result" in json.loads(m["content"])
        ]
        assert views and all(p["citation_view"]["spans"] for p in views)
    # Even recomputing the prompt hash does not bypass the independently derived view.
    tampered = copy.deepcopy(event["stages"][0]["event"])
    for m in tampered["transcript"]:
        if m["role"] == "user" and '"citation_view"' in m["content"]:
            p = json.loads(m["content"])
            p["citation_view"]["spans"][0]["text"] = "forged"
            m["content"] = json.dumps(p, ensure_ascii=False)
    tampered["attempts"][-1]["messages_sha256"] = hashlib.sha256(
        json.dumps(tampered["transcript"][:-1], ensure_ascii=False).encode()
    ).hexdigest()
    with pytest.raises(ValueError, match="citation view"):
        trace_coverage(task, tampered, "single-agent-tools")


@pytest.mark.parametrize(
    "citations",
    [
        [],
        [{"span_id": 0, "quote": "Others may not."}],
        [{"span_id": 99, "quote": "Staff"}],
        [{"span_id": 0, "quote": " "}],
        [{"span_id": 0, "quote": "Staff"}, {"span_id": 0, "quote": "read"}],
        [{"span_id": True, "quote": "Staff"}],
    ],
)
@pytest.mark.parametrize("version", ["v5", "v5.1"])
def test_invalid_quotes_fail_without_judging_or_fallback(dataset, citations, version):
    task = dataset.inputs[0]
    event = branch(
        task,
        seed(task),
        Provider({"kind": "assessment", "proposal": supported(citations)}),
        version=version,
    )
    assert event["decision"]["status"] == "failed"
    assert event["model_calls"] == 1 and not event["adjudication_completed"]


def test_exact_quote_from_unread_span_is_not_accepted(dataset):
    task = dataset.inputs[0]
    session = DocumentTools(task)
    session.execute({"operation": "read_spans", "span_ids": [0]})
    proposal = v5.SupportedProposal.model_validate(
        supported([{"span_id": 1, "quote": "Others may not."}])
    )
    with pytest.raises(ValueError):
        v5.proposal_decision(task, proposal, session)


@pytest.mark.parametrize(
    "candidate,outcome",
    [
        ("initial", "NotMentioned"),
        ("proposal", "needs_review"),
        ("review", "NotMentioned"),
    ],
)
@pytest.mark.parametrize("version", ["v5", "v5.1"])
def test_selection_cannot_relabel_candidate_or_repair_mismatch(
    dataset, candidate, outcome, version
):
    task = dataset.inputs[0]
    event = branch(
        task,
        seed(task, review=True),
        Provider(
            {"kind": "assessment", "proposal": absence()}, judge(candidate, outcome)
        ),
        version=version,
    )
    assert (
        event["decision"]["status"] == "failed" and not event["adjudication_completed"]
    )
    assert event["model_calls"] == 2


@pytest.mark.parametrize(
    "candidate,outcome,status",
    [
        ("initial", "needs_review", "needs_review"),
        ("proposal", "NotMentioned", "completed"),
        ("review", "needs_review", "needs_review"),
    ],
)
def test_selection_preserves_exact_outcome_and_whole_answer(
    dataset, candidate, outcome, status
):
    task = dataset.inputs[0]
    initial = seed(task, review=True)
    provider = Provider(
        {"kind": "assessment", "proposal": absence()}, judge(candidate, outcome)
    )
    event = branch(task, initial, provider)
    assert event["adjudication_completed"] and event["decision"]["status"] == status
    if candidate == "initial":
        assert event["decision"] == initial["decision"]
    elif candidate == "proposal":
        assert event["decision"] == event["stages"][0]["event"]["decision"]
    context = v5.judgment_context(
        VerificationDecision.model_validate(initial["decision"]),
        v5.Assessment.model_validate({"kind": "assessment", "proposal": absence()}),
    )
    assert context["candidates"]["initial"]["outcome"] == "needs_review"
    assert context["candidates"]["proposal"]["outcome"] == "NotMentioned"


def test_bound_initial_and_v4_v5_branches_pass_full_evaluator(dataset, tmp_path):
    write_split(tmp_path, "data", dataset)
    actions = [READ, {"kind": "decision", "answer": supported()}]
    for _ in range(2):
        actions.extend(
            [
                {
                    "kind": "assessment",
                    "proposal": {
                        "outcome": "Entailment",
                        "evidence_span_ids": [0],
                        "reason": "Source.",
                    },
                },
                {"kind": "adjudication", "choice": "adopt", "reason": "Source."},
            ]
        )
    for _ in range(2):
        actions.extend([{"kind": "assessment", "proposal": supported()}, judge()])
    provider = Provider(*actions)
    compare_adjudication(
        tmp_path / "data/inputs.jsonl",
        tmp_path / "run",
        provider=provider,
        public_provider={"model": "fake"},
        config=RunConfig(concurrency=1),
        settings=AdjudicationConfig(),
        cases=1,
        versions=("v4", "v5"),
        initial_version="v5",
    )
    result = analyze_paired(tmp_path / "data", tmp_path / "run", tmp_path / "analysis")
    assert result["actual_model_calls"] == 10
    assert (
        len(
            {
                r["transitions"][0]["initial_event_sha256"]
                for m, r in result["results"].items()
                if m != "initial"
            }
        )
        == 1
    )
    assert all(
        r["summary"]["metrics"]["accuracy"] == 1 for r in result["results"].values()
    )


def test_older_profiles_stay_frozen_and_empty_bound_decision_is_rejected():
    assert (
        adjudication_profile("reviewer", AdjudicationConfig(), "v4")["prompt_sha256"]
        == "a6e59ca07feba432540b4905106a2fa19ace3a496aa260cb6834992ceac10dbc"
    )
    with pytest.raises(ValidationError):
        v5.INITIAL.validate_python({"kind": "decision", "answer": supported([])})


def test_v5_audit_rejects_removed_view_even_with_updated_prompt_hash(dataset):
    task = dataset.inputs[0]
    event = branch(
        task,
        seed(task),
        Provider({"kind": "assessment", "proposal": supported()}, judge()),
    )
    stage = copy.deepcopy(event["stages"][0]["event"])
    for message in stage["transcript"]:
        if message["role"] == "user" and '"citation_view"' in message["content"]:
            payload = json.loads(message["content"])
            del payload["citation_view"]
            message["content"] = json.dumps(payload, ensure_ascii=False)
    stage["attempts"][-1]["messages_sha256"] = hashlib.sha256(
        json.dumps(stage["transcript"][:-1], ensure_ascii=False).encode()
    ).hexdigest()
    with pytest.raises(ValueError, match="required citation view"):
        trace_coverage(task, stage, "single-agent-tools", require_citation_view=True)


@pytest.mark.parametrize("mode", ["self", "reviewer"])
def test_v51_extra_offsets_still_fail_without_repair_or_judge(dataset, mode):
    task = dataset.inputs[0]
    bad = supported([{"span_id": 0, "quote": "Staff may read.", "start": 0, "end": 15}])
    event = branch(
        task,
        seed(task),
        Provider({"kind": "assessment", "proposal": bad}),
        mode,
        "v5.1",
    )
    assert event["decision"]["status"] == "failed"
    assert event["attempts"][0]["error_code"] == "INVALID_AGENT_ACTION"
    assert event["model_calls"] == 1 and not event["adjudication_completed"]


def test_v51_paired_comparison_replays_same_initial_and_rejects_missing_view(
    dataset, tmp_path
):
    write_split(tmp_path, "data", dataset)
    actions = [READ, {"kind": "decision", "answer": supported()}]
    for _ in range(4):
        actions.extend([{"kind": "assessment", "proposal": supported()}, judge()])
    compare_adjudication(
        tmp_path / "data/inputs.jsonl",
        tmp_path / "run",
        provider=Provider(*actions),
        public_provider={"model": "fake"},
        config=RunConfig(concurrency=1),
        settings=AdjudicationConfig(),
        cases=1,
        versions=("v5", "v5.1"),
        initial_version="v5",
    )
    report = analyze_paired(tmp_path / "data", tmp_path / "run", tmp_path / "analysis")
    assert report["actual_model_calls"] == 10
    assert (
        len(
            {
                r["transitions"][0]["initial_event_sha256"]
                for m, r in report["results"].items()
                if m != "initial"
            }
        )
        == 1
    )
    initial = json.loads((tmp_path / "run/initial/events.jsonl").read_text())
    event = json.loads((tmp_path / "run/v5.1-reviewer/events.jsonl").read_text())
    stage = event["stages"][0]["event"]
    for message in stage["transcript"]:
        if message["role"] == "user" and '"citation_view"' in message["content"]:
            payload = json.loads(message["content"])
            del payload["citation_view"]
            message["content"] = json.dumps(payload, ensure_ascii=False)
    stage["attempts"][-1]["messages_sha256"] = hashlib.sha256(
        json.dumps(stage["transcript"][:-1], ensure_ascii=False).encode()
    ).hexdigest()
    event["attempts"] = [a for s in event["stages"] for a in s["event"]["attempts"]]
    with pytest.raises(ValueError, match="required citation view"):
        validate_branch(dataset.inputs[0], event, initial, AgentConfig().tools, "v5.1")


def test_v51_reuses_v5_validation_and_changes_only_assessment_instructions():
    from app.verification import citation_output_adjudication as v51

    settings = AdjudicationConfig()
    initial = v5.initial_profile(settings.initial)
    assert (
        initial["prompt_sha256"]
        == "c31f856c4badea22a54929224cb4a5bcb19377b95324f790b3582e08a5a736ce"
    )
    for mode, expected in {
        "self": "c28ee17f3870bbaa2df796598928a5f720815d46a767c394f31fdac5b79836ae",
        "reviewer": "d457649f60ff6adb8c56cfffe1dc2d119cb779ef893d18a47645dbb21f5843f2",
    }.items():
        assert (
            adjudication_profile(mode, settings, "v5", initial)["prompt_sha256"]
            == expected
        )

    for name in (
        "ASSESSMENT",
        "ADJUDICATION",
        "finish_assessment",
        "finish_adjudication",
        "judgment_context",
    ):
        assert getattr(v51, name) is getattr(v5, name)
    for mode in ("self", "reviewer"):
        assert v51.role_system("adjudication", mode) == v5.role_system(
            "adjudication", mode
        )
        assert (
            v51.role_system("assessment", mode)
            == v5.role_system("assessment", mode) + v51.OUTPUT_RULE
        )
