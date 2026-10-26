import copy
import hashlib
import json
from functools import partial

import pytest

from app.verification.agent import (
    AgentConfig,
    execute_agent,
    execution_profile,
    system_message,
)
from app.verification.baseline import Budget, RunConfig, run
from app.verification.models import EvidenceSpan, VerificationInput
from app.verification.provider import Completion, ProviderError
from app.verification.tools import DocumentTools, ToolLimits
from eval.contract_nli.analyze_run import analyze
from eval.contract_nli.dataset import sha256_file


def tool(operation="read_spans", **kwargs):
    return {"kind": "tool", "request": {"operation": operation, **kwargs}}


def final(label="Entailment", ids=(0,)):
    return {
        "kind": "final",
        "status": "completed",
        "label": label,
        "evidence_span_ids": list(ids),
        "reason": "Source supports this conclusion.",
    }


class ScriptedProvider:
    def __init__(self, *actions, finish="stop"):
        self.actions = list(actions)
        self.calls = []
        self.finish = finish

    def complete(self, messages, **kwargs):
        self.calls.append(copy.deepcopy(messages))
        action = self.actions.pop(0)
        if isinstance(action, Exception):
            raise action
        return Completion(
            action if isinstance(action, str) else json.dumps(action),
            "synthetic",
            "id",
            self.finish,
            {"prompt_tokens": 50, "completion_tokens": 20},
        )


def execute(
    dataset, provider, *, settings=None, config=None, mode="agent", budget=None
):
    config = config or RunConfig()
    return execute_agent(
        dataset.inputs[0],
        provider,
        config,
        budget or Budget(config),
        settings=settings or AgentConfig(),
        mode=mode,
    )


def test_agent_selects_tool_observes_result_then_submits_evidence(dataset):
    provider = ScriptedProvider(tool(span_ids=[0]), final())
    row = execute(dataset, provider)
    assert row["decision"]["status"] == "completed"
    assert row["model_calls"] == 2 and len(row["tool_events"]) == 1
    initial = json.loads(provider.calls[0][1]["content"])
    assert "text" not in initial and "gold" not in initial
    assert set(initial["span_index"][0]) == {"span_id", "start", "end"}
    assert dataset.inputs[0].text not in json.dumps(provider.calls[0])
    result = json.loads(provider.calls[1][-1]["content"])["tool_result"]
    assert result["passages"][0]["text"] == dataset.inputs[0].text[:15]
    assert row["final_evidence_checks"][0]["checks"][0]["valid"]


@pytest.mark.parametrize(
    "first,answer,reason",
    [
        (None, final("NotMentioned", ()), "SOURCE_NOT_OBSERVED"),
        (None, final(), "SOURCE_NOT_OBSERVED"),
        (tool(span_ids=[0]), final(ids=(1,)), "EVIDENCE_NOT_OBSERVED"),
        (tool("read_document", start=0, length=2), final(), "EVIDENCE_NOT_OBSERVED"),
        (tool(span_ids=[0]), final(ids=(999,)), "INVALID_FINAL_DECISION"),
        (tool(span_ids=[0]), final(ids=(0, 0)), "INVALID_FINAL_DECISION"),
    ],
)
def test_final_gate_rejects_unseen_partial_and_invalid_evidence(
    dataset, first, answer, reason
):
    provider = ScriptedProvider(*([first] if first else []), answer)
    row = execute(dataset, provider)
    assert row["decision"]["reason"] == reason
    assert row["decision"]["label"] is None


@pytest.mark.parametrize(
    "action",
    [
        "```json\n{}\n```",
        '{"kind":"final","kind":"tool"}',
        {"kind": "tool", "request": {"operation": "exec", "command": "untrusted"}},
        {**final(), "case_id": "spoofed"},
        tool(span_ids=[True]),
        {
            "tool": {
                "request": {
                    "operation": "search_clauses",
                    "query": "reverse engineer",
                    "limit": 5,
                }
            }
        },
    ],
)
def test_bad_action_is_not_executed_or_semantically_retried(dataset, action):
    provider = ScriptedProvider(action)
    row = execute(dataset, provider)
    assert row["decision"]["reason"] == "INVALID_AGENT_ACTION"
    assert len(provider.calls) == 1 and row["tool_events"] == []


def test_truncated_valid_tool_json_is_not_executed(dataset):
    row = execute(dataset, ScriptedProvider(tool(span_ids=[0]), finish="length"))
    assert row["decision"]["reason"] == "OUTPUT_NOT_COMPLETE"
    assert not row["tool_events"]


def test_model_can_explicitly_abstain_without_source(dataset):
    row = execute(
        dataset,
        ScriptedProvider(
            {
                "kind": "final",
                "status": "needs_review",
                "label": None,
                "evidence_span_ids": [],
                "reason": "Insufficient evidence.",
            }
        ),
    )
    assert row["decision"]["status"] == "needs_review"
    assert row["decision"]["reason"] == "Insufficient evidence."


@pytest.mark.parametrize(
    "settings,reason,calls,tools",
    [
        (AgentConfig(max_steps=1), "STEP_BUDGET", 1, 1),
        (AgentConfig(max_repeated_tool_requests=1), "REPEATED_TOOL_REQUEST", 2, 1),
        (AgentConfig(max_model_calls=1), "CASE_MODEL_CALL_BUDGET", 1, 1),
        (AgentConfig(max_reserved_tokens=1), "CASE_TOKEN_BUDGET", 0, 0),
        (AgentConfig(tools=ToolLimits(max_calls=1)), "TOOL_CALL_BUDGET", 2, 2),
        (
            AgentConfig(tools=ToolLimits(max_returned_characters=1)),
            "TOOL_CHARACTER_BUDGET",
            1,
            1,
        ),
    ],
)
def test_bounded_loop_has_no_hidden_continuation(
    dataset, settings, reason, calls, tools
):
    provider = ScriptedProvider(*[tool(span_ids=[0])] * 10)
    row = execute(dataset, provider, settings=settings)
    assert row["decision"]["status"] == "needs_review"
    assert row["decision"]["reason"] == reason
    assert len(provider.calls) == calls and len(row["tool_events"]) == tools


def test_context_preflight_does_not_truncate_or_call(dataset):
    provider = ScriptedProvider()
    row = execute(dataset, provider, config=RunConfig(context_token_limit=1))
    assert row["decision"]["reason"] == "CONTEXT_PREFLIGHT_EXCEEDED"
    assert not provider.calls


def test_retry_spends_case_call_budget(dataset, monkeypatch):
    config = RunConfig()
    budget = Budget(config)
    monkeypatch.setattr(budget.stopped, "wait", lambda seconds: None)
    provider = ScriptedProvider(
        ProviderError("CONNECTION_ERROR", retryable=True), final()
    )
    row = execute(
        dataset, provider, settings=AgentConfig(max_model_calls=1), budget=budget
    )
    assert row["decision"]["reason"] == "CASE_MODEL_CALL_BUDGET"
    assert row["attempts"][0]["error_code"] == "CONNECTION_ERROR"
    assert len(provider.calls) == budget.calls == 1


@pytest.mark.parametrize("error", ["HTTP_429", "HTTP_403"])
def test_provider_circuit_stops_all_queued_agent_cases(dataset, error):
    config = RunConfig(max_rate_limit_events=1)
    budget = Budget(config)
    provider = ScriptedProvider(ProviderError(error, retryable=error == "HTTP_429"))
    rows = [execute(dataset, provider, config=config, budget=budget) for _ in range(10)]
    assert len(provider.calls) == budget.calls == 1
    assert all(row["decision"]["status"] == "failed" for row in rows)


def test_case_deadline_in_global_pacing_queue_is_not_charged(dataset, monkeypatch):
    now = [0.0]
    monkeypatch.setattr("app.verification.baseline.time.monotonic", lambda: now[0])
    config = RunConfig(min_request_interval=10)
    budget = Budget(config)
    monkeypatch.setattr(
        budget.stopped, "wait", lambda seconds: now.__setitem__(0, now[0] + seconds)
    )
    provider = ScriptedProvider(tool(span_ids=[0]), final())
    row = execute(
        dataset,
        provider,
        config=config,
        budget=budget,
        settings=AgentConfig(max_seconds=3),
    )
    assert row["decision"]["reason"] == "CASE_DEADLINE"
    assert now[0] == 3 and len(provider.calls) == budget.calls == 1


def test_late_model_response_never_executes_tool(dataset, monkeypatch):
    now = [0.0]
    monkeypatch.setattr("app.verification.baseline.time.monotonic", lambda: now[0])

    class LateProvider(ScriptedProvider):
        def complete(self, *args, **kwargs):
            response = super().complete(*args, **kwargs)
            now[0] += 4
            return response

    row = execute(
        dataset, LateProvider(tool(span_ids=[0])), settings=AgentConfig(max_seconds=3)
    )
    assert row["decision"]["reason"] == "CASE_DEADLINE"
    assert not row["tool_events"]


def test_fixed_retrieval_is_deterministic_and_uses_one_model_call(dataset):
    providers = [ScriptedProvider(final()) for _ in range(2)]
    rows = [execute(dataset, p, mode="fixed") for p in providers]
    assert all(r["decision"]["status"] == "completed" for r in rows)
    assert providers[0].calls == providers[1].calls
    assert len(providers[0].calls) == 1
    assert len(rows[0]["tool_calls"]) >= 6
    assert all(c["step"] == 0 for c in rows[0]["tool_calls"])
    assert rows[0]["tool_calls"] == rows[1]["tool_calls"]


def test_fixed_prompt_advertises_final_decision_schema_only():
    fixed_schema = json.loads(system_message("fixed").split("Action JSON Schema:\n")[1])
    agent_schema = json.loads(system_message("agent").split("Action JSON Schema:\n")[1])
    assert fixed_schema["properties"]["kind"]["const"] == "final"
    assert "ToolAction" not in json.dumps(fixed_schema)
    assert "ToolAction" in json.dumps(agent_schema)


def test_fixed_control_cannot_choose_extra_tools_and_respects_tool_budget(dataset):
    row = execute(dataset, ScriptedProvider(tool(span_ids=[0])), mode="fixed")
    assert row["decision"]["reason"] == "FIXED_POLICY_REQUESTED_MORE_EVIDENCE"
    provider = ScriptedProvider()
    row = execute(
        dataset,
        provider,
        mode="fixed",
        settings=AgentConfig(tools=ToolLimits(max_calls=1)),
    )
    assert row["decision"]["reason"] == "TOOL_CALL_BUDGET"
    assert not provider.calls


def test_controller_visibility_gate_checks_long_spans_without_spending_tool_calls():
    text = "x" * 9000
    task = VerificationInput(
        case_id="synthetic:long",
        document_id="long",
        hypothesis_id="h",
        hypothesis="Claim.",
        text=text,
        spans=(EvidenceSpan(span_id=7, start=0, end=9000),),
        source_url="https://example.test/long",
        document_sha256=hashlib.sha256(text.encode()).hexdigest(),
    )
    session = DocumentTools(task, ToolLimits(max_calls=2))
    session.execute({"operation": "read_document", "start": 0, "length": 8000})
    assert not session.check_span_visibility((7,))[0].valid
    session.execute({"operation": "read_document", "start": 8000, "length": 1000})
    assert session.check_span_visibility((7,))[0].valid
    assert not session.check_span_visibility((999,))[0].valid
    assert len(session.events) == 2


def test_agent_run_snapshots_profile_subset_and_is_independently_scoreable(
    dataset, tmp_path
):
    prepared = tmp_path / "dataset"
    prepared.mkdir()
    inputs, gold = prepared / "inputs.jsonl", prepared / "gold.jsonl"
    inputs.write_text(
        "\n".join(t.model_dump_json() for t in dataset.inputs), encoding="utf-8"
    )
    gold.write_text(
        "\n".join(t.model_dump_json() for t in dataset.gold), encoding="utf-8"
    )
    (prepared / "manifest.json").write_text(
        json.dumps(
            {
                "split": "dev",
                "inputs_sha256": sha256_file(inputs),
                "gold_sha256": sha256_file(gold),
            }
        ),
        encoding="utf-8",
    )
    settings = AgentConfig()
    output = tmp_path / "run"
    manifest = run(
        inputs,
        output,
        provider=ScriptedProvider(tool(span_ids=[0]), final()),
        public_provider={"requested_model": "synthetic"},
        config=RunConfig(concurrency=1),
        case_limit=1,
        task_executor=partial(execute_agent, settings=settings),
        execution_profile=execution_profile("agent", settings),
    )
    assert manifest["cases"] == 1 and manifest["calls"] == 2
    assert manifest["baseline"] == "single-agent-tools"
    assert manifest["execution_profile"]["settings"]["max_steps"] == 8
    assert (
        manifest["prompt_sha256"]
        != execution_profile("fixed", settings)["prompt_sha256"]
    )
    assert (output / "code/app/verification/agent.py").exists()
    assert not (output / "gold.jsonl").exists()
    analyze(prepared, output, tmp_path / "analysis")
    assert (tmp_path / "analysis/summary.json").exists()
    with pytest.raises(ValueError, match="supplied together"):
        run(
            inputs,
            tmp_path / "bad",
            provider=ScriptedProvider(),
            public_provider={},
            config=RunConfig(),
            task_executor=execute_agent,
        )
