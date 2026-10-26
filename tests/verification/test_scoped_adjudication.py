import hashlib
import json

import pytest
from pydantic import ValidationError

from app.verification import compact_adjudication as v3
from app.verification import scoped_adjudication as v4
from app.verification.adjudication import AdjudicationConfig, execute_adjudicated
from app.verification.adjudication_runner import compare_adjudication
from app.verification.agent import AgentConfig, execute_agent
from app.verification.baseline import Budget, RunConfig, read_inputs
from app.verification.models import EvidenceSpan, VerificationInput
from app.verification.provider import Completion
from eval.contract_nli.analyze_adjudication import analyze_paired, validate_branch
from eval.contract_nli.prepare import write_split
from eval.contract_nli.synthetic_scope import prepare, records


class Provider:
    def __init__(self, *actions):
        self.actions = list(actions)
        self.prompts = []

    def complete(self, messages, **kwargs):
        self.prompts.append(messages)
        return Completion(
            json.dumps(self.actions.pop(0)),
            "fake",
            "id",
            "stop",
            {"prompt_tokens": 10, "completion_tokens": 5},
        )


def absence(ids):
    return {
        "kind": "assessment",
        "proposal": {
            "outcome": "NotMentioned",
            "checked_span_ids": ids,
            "reason": "The inspected passages do not address the hypothesis.",
        },
    }


def judge(choice="adopt"):
    return {"kind": "adjudication", "choice": choice, "reason": "Source comparison."}


def long_task():
    sentences = [f"Notice address {i} is recorded." for i in range(25)]
    text = "\n".join(sentences)
    spans, cursor = [], 0
    for i, sentence in enumerate(sentences):
        spans.append(EvidenceSpan(span_id=i, start=cursor, end=cursor + len(sentence)))
        cursor += len(sentence) + 1
    return VerificationInput(
        case_id="long",
        document_id="1",
        hypothesis_id="h",
        hypothesis="The fee is ten dollars.",
        text=text,
        spans=tuple(spans),
        source_url="urn:synthetic",
        document_sha256=hashlib.sha256(text.encode()).hexdigest(),
    )


def initial(task, read_all=True):
    request = (
        {"operation": "read_document", "start": 0, "length": 8000}
        if read_all
        else {"operation": "read_spans", "span_ids": [0]}
    )
    config = RunConfig()
    return execute_agent(
        task,
        Provider(
            {"kind": "tool", "request": request},
            {
                "kind": "decision",
                "label": "NotMentioned",
                "evidence_span_ids": [],
                "reason": "No fee in source.",
            },
        ),
        config,
        Budget(config),
        settings=AgentConfig(),
        policy="v4",
    )


@pytest.mark.parametrize("mode", ["self", "reviewer"])
@pytest.mark.parametrize("choice", ["keep", "adopt", "review"])
def test_more_than_twenty_checks_replay_and_select_immutable_candidates(mode, choice):
    task = long_task()
    seed = initial(task)
    config = RunConfig()
    provider = Provider(absence(list(range(25))), judge(choice))
    event = execute_adjudicated(
        task,
        provider,
        config,
        Budget(config),
        settings=AdjudicationConfig(),
        mode=mode,
        initial=seed,
        version="v4",
    )
    report = validate_branch(task, event, seed, AgentConfig().tools, "v4")
    assert len(report.proposal.checked_span_ids) == 25
    assert event["adjudication_completed"] and event["model_calls"] == 2
    assert event["decision"]["evidence_span_ids"] == []
    assert event["decision"]["status"] == (
        "needs_review" if choice == "review" else "completed"
    )
    if choice == "keep":
        assert event["decision"] == seed["decision"]
    if choice == "adopt":
        assert event["decision"] == event["stages"][0]["event"]["decision"]
    with pytest.raises(ValidationError):
        v3.Assessment.model_validate(absence(list(range(25))))


@pytest.mark.parametrize(
    "ids,read_all",
    [
        (list(range(25)) + [24], True),
        (list(range(26)), True),
        (list(range(25)), False),
        ([True], True),
        ([], True),
    ],
)
def test_larger_absence_record_still_rejects_invalid_source_without_fallback(
    ids, read_all
):
    task = long_task()
    seed = initial(task, read_all)
    config = RunConfig()
    provider = Provider(absence(ids))
    event = execute_adjudicated(
        task,
        provider,
        config,
        Budget(config),
        settings=AdjudicationConfig(),
        mode="reviewer",
        initial=seed,
        version="v4",
    )
    validate_branch(task, event, seed, AgentConfig().tools, "v4")
    assert event["decision"]["status"] == "failed"
    assert event["model_calls"] == 1 and not event["adjudication_completed"]


@pytest.mark.parametrize("label", ["Entailment", "Contradiction"])
def test_v4_can_change_absence_to_either_supported_label(dataset, label):
    # Controller is deliberately not a semantic oracle; real model runs test meaning.
    task = dataset.inputs[0]
    seed = initial(task)
    config = RunConfig()
    provider = Provider(
        {
            "kind": "assessment",
            "proposal": {
                "outcome": label,
                "evidence_span_ids": [0],
                "reason": "Mock candidate.",
            },
        },
        judge(),
    )
    event = execute_adjudicated(
        task,
        provider,
        config,
        Budget(config),
        settings=AdjudicationConfig(),
        mode="reviewer",
        initial=seed,
        version="v4",
    )
    validate_branch(task, event, seed, AgentConfig().tools, "v4")
    assert event["decision"]["label"] == label


def test_v3_v4_four_branches_are_auditable_and_share_the_same_initial(
    dataset, tmp_path
):
    write_split(tmp_path, "data", dataset)
    actions = [
        {"kind": "tool", "request": {"operation": "read_spans", "span_ids": [0]}},
        {
            "kind": "decision",
            "label": "Entailment",
            "evidence_span_ids": [0],
            "reason": "Source.",
        },
    ]
    for _ in range(4):
        actions.extend((absence([0]), judge()))
    provider = Provider(*actions)
    compare_adjudication(
        tmp_path / "data/inputs.jsonl",
        tmp_path / "run",
        provider=provider,
        public_provider={"model": "fake"},
        config=RunConfig(concurrency=1),
        settings=AdjudicationConfig(),
        cases=1,
        versions=("v3", "v4"),
    )
    result = analyze_paired(tmp_path / "data", tmp_path / "run", tmp_path / "analysis")
    assert result["actual_model_calls"] == 10
    branches = [v for k, v in result["results"].items() if k != "initial"]
    assert len({v["transitions"][0]["initial_event_sha256"] for v in branches}) == 1
    assert all(
        v["transitions"][0]["controller_changes"]["label"]["after"] == "NotMentioned"
        for v in branches
    )
    assert len(provider.prompts) == 10


def test_synthetic_fixtures_export_balanced_separated_records_without_overwrite(
    tmp_path,
):
    output = tmp_path / "data"
    manifest = prepare(output)
    tasks = read_inputs(output / "inputs.jsonl")
    assert len(tasks) == 12 and manifest["label_counts"] == {
        "Entailment": 4,
        "Contradiction": 4,
        "NotMentioned": 4,
    }
    assert all(
        "family" not in json.loads(line) and "label" not in json.loads(line)
        for line in (output / "inputs.jsonl").read_text().splitlines()
    )
    _, gold, _ = records()
    for task, answer in zip(tasks, gold, strict=True):
        assert all(i < len(task.spans) - 1 for i in answer.evidence_span_ids)
    with pytest.raises(ValueError):
        prepare(output)


def test_v4_schema_changes_only_absence_capacity():
    old = v3.Assessment.model_json_schema()["$defs"]["AbsenceProposal"]["properties"][
        "checked_span_ids"
    ]
    new = v4.Assessment.model_json_schema()["$defs"]["AbsenceProposal"]["properties"][
        "checked_span_ids"
    ]
    assert old["maxItems"] == 20 and "maxItems" not in new
    assert new["minItems"] == 1
    assert v4.ADJUDICATION is v3.ADJUDICATION


def test_exported_synthetic_dataset_works_with_independent_evaluator(tmp_path):
    prepare(tmp_path / "data")
    provider = Provider(
        {"kind": "tool", "request": {"operation": "read_document", "length": 8000}},
        {
            "kind": "decision",
            "label": "NotMentioned",
            "evidence_span_ids": [],
            "reason": "Access is not a license.",
        },
        absence([0]),
        judge(),
        absence([0]),
        judge(),
    )
    compare_adjudication(
        tmp_path / "data/inputs.jsonl",
        tmp_path / "run",
        provider=provider,
        public_provider={"model": "fake"},
        config=RunConfig(concurrency=1),
        settings=AdjudicationConfig(),
        cases=1,
        versions=("v4",),
    )
    result = analyze_paired(tmp_path / "data", tmp_path / "run", tmp_path / "analysis")
    assert result["actual_model_calls"] == 6
    assert all(
        r["summary"]["metrics"]["accuracy"] == 1 for r in result["results"].values()
    )
