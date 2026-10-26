"""Exercise the actual transport/controller/journal gate without network access."""

import json
from collections import deque
from pathlib import Path
from urllib.error import HTTPError

import pytest

from app.verification.native_actions import NativeActionProvider
from app.verification.provider import ProviderConfig
from scripts import probe_direct_action_chain as probe

CONFIG = ProviderConfig(
    "https://direct.example/v1/chat/completions", "test-model", "private-chain-key"
)


def pilot_dataset(tmp_path, count=2):
    """A local label-free long source and separate evaluator file."""
    from app.verification.models import EvidenceSpan

    dataset = tmp_path / "dataset"
    dataset.mkdir()
    original = probe.task()
    text = original.text + "\n" + "x" * 8900
    tasks = [
        original.model_copy(
            update={
                "case_id": f"public:13:{i}",
                "document_id": "13",
                "hypothesis_id": str(i),
                "text": text,
                "document_sha256": __import__("hashlib")
                .sha256(text.encode())
                .hexdigest(),
                "spans": (EvidenceSpan(span_id=0, start=0, end=56),),
            }
        )
        for i in range(count)
    ]
    (dataset / "inputs.jsonl").write_text(
        "".join(t.model_dump_json() + "\n" for t in tasks), encoding="utf-8"
    )
    (dataset / "gold.jsonl").write_text(
        "".join(
            json.dumps(
                {
                    "case_id": t.case_id,
                    "document_id": "13",
                    "hypothesis_id": t.hypothesis_id,
                    "split": "dev",
                    "label": "Entailment",
                    "evidence_span_ids": [0],
                }
            )
            + "\n"
            for t in tasks
        ),
        encoding="utf-8",
    )
    probe.atomic_json(
        dataset / "manifest.json",
        {
            "split": "dev",
            "inputs_sha256": probe.digest(dataset / "inputs.jsonl"),
            "gold_sha256": probe.digest(dataset / "gold.jsonl"),
        },
    )
    return dataset, tasks


def test_public_long_source_is_frozen_and_scored_only_after_collection(
    tmp_path, monkeypatch
):
    from scripts import run_coordinate_contract_pilot as pilot

    dataset, tasks = pilot_dataset(tmp_path, count=1)
    root = tmp_path / "pilot"
    original_read = Path.read_bytes

    def no_gold(self):
        assert self.name != "gold.jsonl", "collector opened evaluator gold"
        return original_read(self)

    with monkeypatch.context() as guard:
        guard.setattr(Path, "read_bytes", no_gold)
        plan = pilot.prepare(dataset, root, CONFIG, count=1)
        assert plan["order"][0]["case_id"] == tasks[0].case_id
        assert probe.read(root / "case-00/plan.json")["task"] == tasks[0].model_dump(
            mode="json"
        )
        sent = opener(
            guard,
            [
                {
                    "kind": "tool",
                    "request": {
                        "operation": "read_document",
                        "start": 0,
                        "length": 8000,
                    },
                },
                {
                    "kind": "tool",
                    "request": {
                        "operation": "read_document",
                        "start": 8000,
                        "length": len(tasks[0].text) - 8000,
                    },
                },
                {
                    "kind": "decision",
                    "answer": {
                        "outcome": "Entailment",
                        "citations": [
                            {
                                "span_id": 0,
                                "quote": tasks[0].text[:56],
                                "start": 0,
                                "end": 56,
                            }
                        ],
                        "reason": "Source permits access.",
                    },
                },
            ],
        )
        state = pilot.execute(root, CONFIG)
    assert state["status"] == "finished" and len(sent) == 3
    result = pilot.audit(root, root / "audit")
    assert result["protocol_completed"] == result["full_source_coverage_cases"] == 1
    assert (
        result["metrics"]["accuracy"] == result["metrics"]["joint_exact_accuracy"] == 1
    )
    assert result == pilot.audit(root, root / "recheck")
    with pytest.raises(ValueError, match="never resend"):
        pilot.execute(root, CONFIG)


@pytest.mark.parametrize(
    "code", ["RATE_LIMIT_CIRCUIT_OPEN", "HTTP_401", "CREDENTIAL_ECHO"]
)
def test_public_pilot_global_stop_does_not_dispatch_later_case(
    tmp_path, monkeypatch, code
):
    from scripts import run_coordinate_contract_pilot as pilot

    dataset, _ = pilot_dataset(tmp_path)
    root = tmp_path / "pilot"
    pilot.prepare(dataset, root, CONFIG, count=2)
    calls = []

    def stopped(path, profile):
        calls.append(path.name)
        probe.atomic_json(path / "collection.json", {"reason": code})
        return {
            "reason": code,
            "decision_status": "failed",
            "accounting": {"recorded_requests": 1},
        }

    monkeypatch.setattr(pilot.chain, "execute", stopped)
    monkeypatch.setattr(pilot, "records", lambda path: ({}, []))
    result = pilot.execute(root, CONFIG)
    assert calls == ["case-00"] and result["stop"] == code
    assert result["unrun_case_ids"] == ["public:13:1"]


def test_public_pilot_freeze_and_unknown_interrupt_block_sending(tmp_path, monkeypatch):
    from scripts import run_coordinate_contract_pilot as pilot

    dataset, _ = pilot_dataset(tmp_path)
    root = tmp_path / "pilot"
    pilot.prepare(dataset, root, CONFIG, count=2)
    original = (dataset / "inputs.jsonl").read_bytes()
    (dataset / "inputs.jsonl").write_bytes(original + b"\n")
    with pytest.raises(ValueError, match="inputs changed"):
        pilot.execute(root, CONFIG)
    (dataset / "inputs.jsonl").write_bytes(original)

    def interrupted(*args):
        raise RuntimeError("unknown after send")

    monkeypatch.setattr(pilot.chain, "execute", interrupted)
    with pytest.raises(RuntimeError, match="unknown"):
        pilot.execute(root, CONFIG)
    assert probe.read(root / "collection.json")["status"] == "interrupted"
    with pytest.raises(ValueError, match="never resend"):
        pilot.execute(root, CONFIG)
    with pytest.raises(ValueError, match="cannot be scored"):
        pilot.audit(root, root / "audit")


def test_public_pilot_service_window_crosses_case_boundaries():
    from scripts import run_coordinate_contract_pilot as pilot

    receipts = [(i, {"kind": "error", "code": "HTTP_503"}) for i in range(2)]
    assert pilot.batch_stop("HTTP_503", None, receipts) is None
    receipts.append((3, {"kind": "error", "code": "TIMEOUT"}))
    assert pilot.batch_stop("TIMEOUT", None, receipts) == "SERVICE_ERROR_CIRCUIT_OPEN"


def test_public_pilot_stopped_and_unrun_cases_remain_in_score_denominator(
    tmp_path, monkeypatch
):
    from scripts import run_coordinate_contract_pilot as pilot

    dataset, _ = pilot_dataset(tmp_path)
    root = tmp_path / "pilot"
    pilot.prepare(dataset, root, CONFIG, count=2)
    sent = opener(
        monkeypatch, [HTTPError(CONFIG.endpoint, 401, "unauthorized", {}, None)]
    )
    state = pilot.execute(root, CONFIG)
    result = pilot.audit(root, root / "audit")
    assert state["stop"] == "HTTP_401" and len(sent) == 1
    assert result["planned_cases"] == result["metrics"]["cases"] == 2
    assert result["metrics"]["status_counts"] == {"failed": 1, "missing": 1}
    assert result["accounting"]["unknown_usage_requests"] == 1
    assert result["accounting"]["unknown_inflight"] == 0


def actions():
    return [
        {"kind": "tool", "request": {"operation": "read_spans", "span_ids": [0]}},
        {
            "kind": "decision",
            "answer": {
                "outcome": "Entailment",
                "citations": [
                    {"span_id": 0, "quote": probe.task().text.splitlines()[0]}
                ],
                "reason": "The source permits access.",
            },
        },
    ]


def opener(monkeypatch, sequence):
    queue, sent = deque(sequence), []

    class Response:
        def __init__(self, action):
            self.action = action
            self.headers = {}

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self, size):
            return json.dumps(
                {
                    "id": "offline-response",
                    "model": "test-model",
                    "choices": [
                        {
                            "finish_reason": "tool_calls",
                            "message": {
                                "content": None,
                                "tool_calls": [
                                    {
                                        "type": "function",
                                        "function": {
                                            "name": "submit_contract_action",
                                            "arguments": json.dumps(self.action),
                                        },
                                    }
                                ],
                            },
                        }
                    ],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 5},
                }
            ).encode()

    class Opener:
        def open(self, request, timeout):
            sent.append(json.loads(request.data))
            action = queue.popleft()
            if isinstance(action, BaseException):
                raise action
            return Response(action)

    monkeypatch.setattr(
        "app.verification.provider.build_opener", lambda *args: Opener()
    )
    return sent


def prepared(tmp_path):
    root = tmp_path / "probe"
    probe.prepare(root, NativeActionProvider(CONFIG).public())
    return root


def fast_budget(monkeypatch):
    # Avoid spinning against the wall clock in an offline test. The real budget,
    # journal and reserve function still execute; only its next-slot clock is due.
    reserve = probe.ServiceBudget.reserve

    def due(self, *args, **kwargs):
        self.next_request_at = 0
        return reserve(self, *args, **kwargs)

    monkeypatch.setattr(probe.ServiceBudget, "reserve", due)


def test_native_chain_is_audited_without_another_provider_call(tmp_path, monkeypatch):
    root = prepared(tmp_path)
    sent = opener(monkeypatch, actions())
    fast_budget(monkeypatch)
    result = probe.execute(root, CONFIG)
    assert result["chain_gate_passed"] is True
    assert result["native_completions"] == 2 and result["tool_calls"] == 1
    assert result["accounting"]["recorded_requests"] == 2
    assert result["accounting"]["known_prompt_tokens"] == 20
    assert len(sent) == 2 and "tool" in sent[1]["messages"][-1]["content"]
    assert probe.audit(root, root / "recheck") == result
    assert len(sent) == 2
    with pytest.raises(ValueError, match="never resend"):
        probe.execute(root, CONFIG)
    assert CONFIG.api_key not in "".join(
        p.read_text(encoding="utf-8", errors="ignore") for p in root.rglob("*.json")
    )


@pytest.mark.parametrize("failure", ["unread", "extra", "quote", "tool"])
def test_invalid_chain_cannot_pass_gate(tmp_path, monkeypatch, failure):
    root = prepared(tmp_path)
    sequence = actions()
    if failure == "unread":
        sequence = sequence[1:]
    elif failure == "extra":
        sequence[1]["answer"]["citations"][0]["start"] = 0
    elif failure == "quote":
        sequence[1]["answer"]["citations"][0]["quote"] = "Invented permission."
    else:
        sequence = [
            {"kind": "tool", "request": {"operation": "run_shell", "command": "fake"}}
        ]
    sent = opener(monkeypatch, sequence)
    fast_budget(monkeypatch)
    result = probe.execute(root, CONFIG)
    assert result["chain_gate_passed"] is False
    assert result["decision_status"] == "failed"
    assert len(sent) == len(sequence)


def test_unknown_inflight_is_preserved_and_cannot_be_resent(tmp_path, monkeypatch):
    root = prepared(tmp_path)
    sent = opener(monkeypatch, [KeyboardInterrupt()])
    fast_budget(monkeypatch)
    with pytest.raises(KeyboardInterrupt):
        probe.execute(root, CONFIG)
    record = probe.read(root / "collection.json")
    assert (
        record["status"] == "interrupted"
        and record["accounting"]["unknown_inflight"] == 1
    )
    with pytest.raises(ValueError, match="never resend"):
        probe.execute(root, CONFIG)
    with pytest.raises(ValueError, match="unknown inflight"):
        probe.audit(root, root / "recheck")
    assert len(sent) == 1


def test_first_429_stops_without_fallback_or_second_call(tmp_path, monkeypatch):
    root = prepared(tmp_path)
    sent = opener(
        monkeypatch,
        [HTTPError(CONFIG.endpoint, 429, "limited", {"Retry-After": "1"}, None)],
    )
    fast_budget(monkeypatch)
    result = probe.execute(root, CONFIG)
    assert result["chain_gate_passed"] is False
    assert probe.read(root / "collection.json")["reason"] == "RATE_LIMIT_CIRCUIT_OPEN"
    assert result["accounting"]["recorded_requests"] == 1
    assert result["accounting"]["unknown_usage_requests"] == 1
    assert len(sent) == 1


@pytest.mark.parametrize("mutation", ["plan", "snapshot", "provider"])
def test_frozen_change_stops_before_network(tmp_path, monkeypatch, mutation):
    root = prepared(tmp_path)
    sent = opener(monkeypatch, [])
    config = CONFIG
    if mutation == "plan":
        plan = probe.read(root / "plan.json")
        plan["task"]["hypothesis"] = "Altered claim"
        probe.atomic_json(root / "plan.json", plan)
    elif mutation == "snapshot":
        (root / "code/scripts/check_direct_provider.py").write_text(
            "changed", encoding="utf-8"
        )
    else:
        config = ProviderConfig(CONFIG.endpoint, "other-model", CONFIG.api_key)
    with pytest.raises(ValueError):
        probe.execute(root, config)
    assert sent == [] and not (root / "journal.sqlite3").exists()


def test_audit_detects_wire_and_receipt_tampering(tmp_path, monkeypatch):
    root = prepared(tmp_path)
    opener(monkeypatch, actions())
    fast_budget(monkeypatch)
    probe.execute(root, CONFIG)
    path = next((root / "wire").glob("*.native.json"))
    native = probe.read(path)
    native["arguments"] = "{}"
    probe.atomic_json(path, native)
    with pytest.raises(ValueError, match="normalization"):
        probe.audit(root, root / "native-tampered-audit")


def test_missing_isolated_key_does_not_fallback_or_create_run(
    tmp_path, monkeypatch, capsys
):
    profile, root = tmp_path / "direct.env", tmp_path / "not-prepared"
    profile.write_text(
        "LLM_BASE_URL=https://direct.example/v1\nLLM_MODEL=test-model\nLLM_API_KEY=\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("LLM_API_KEY", CONFIG.api_key)
    monkeypatch.setattr(
        "sys.argv",
        ["probe", "prepare", "--env-file", str(profile), "--output", str(root)],
    )
    assert probe.main() == 2
    assert json.loads(capsys.readouterr().out)["missing"] == ["LLM_API_KEY"]
    assert not root.exists()


def test_known_incompatible_deepseek_profile_stops_before_network(
    tmp_path, monkeypatch, capsys
):
    profile, root = tmp_path / "deepseek.env", tmp_path / "not-prepared"
    profile.write_text(
        "LLM_BASE_URL=https://api.deepseek.com\nLLM_MODEL=deepseek-flash\nLLM_API_KEY=private-chain-key\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(
        "sys.argv",
        ["probe", "prepare", "--env-file", str(profile), "--output", str(root)],
    )
    sent = opener(monkeypatch, [])
    assert probe.main() == 2
    result = json.loads(capsys.readouterr().out)
    assert result["error_code"] == "DEEPSEEK_NATIVE_ADAPTER_REQUIRED"
    assert result["api_calls"] == 0 and sent == [] and not root.exists()


def test_audit_does_not_read_profile(tmp_path, monkeypatch):
    root = prepared(tmp_path)
    opener(monkeypatch, actions())
    fast_budget(monkeypatch)
    probe.execute(root, CONFIG)
    monkeypatch.setattr(
        probe, "load", lambda *args: pytest.fail("audit read private profile")
    )
    monkeypatch.setattr(
        "sys.argv",
        [
            "probe",
            "audit",
            "--output",
            str(root),
            "--audit-output",
            str(root / "cli-audit"),
            "--env-file",
            str(Path("missing.env")),
        ],
    )
    assert probe.main() == 0


def test_guided_prompt_requires_explicit_provider(monkeypatch):
    from app.verification.provider import ProviderError

    sent = opener(monkeypatch, [])
    with pytest.raises(ProviderError, match="UNKNOWN_ACTION_PROTOCOL"):
        NativeActionProvider(CONFIG).complete(
            [{"role": "system", "content": probe.guided.system()}],
            timeout=1,
            max_output_tokens=100,
        )
    assert sent == []


def test_guided_last_available_reply_can_complete_decision(monkeypatch):
    from app.verification.agent import AgentConfig
    from app.verification.baseline import Budget, RunConfig

    sent = opener(monkeypatch, actions())
    config = RunConfig(max_calls=2, max_attempts=1, min_request_interval=0)
    event = probe.guided.execute_initial(
        probe.task(),
        probe.make_provider(CONFIG, "completion-guided-v1"),
        config,
        Budget(config),
        settings=AgentConfig(max_steps=2, max_model_calls=2),
    )
    assert event["decision"]["status"] == "completed"
    control = event["control_events"][-1]
    assert control["phase"] == "final" and control["remaining_case_model_calls"] == 1
    assert "INCLUDE THIS response" in control["instruction"]
    assert "No tools in this phase" in control["instruction"]
    assert len(sent) == 2
    assert (
        sent[-1]["tools"][0]["function"]["parameters"]
        == probe.bound.INITIAL.json_schema()
    )


def test_guided_final_phase_still_rejects_another_tool(monkeypatch):
    from app.verification.agent import AgentConfig
    from app.verification.baseline import Budget, RunConfig

    sequence = [
        actions()[0],
        {"kind": "tool", "request": {"operation": "read_spans", "span_ids": [1]}},
    ]
    opener(monkeypatch, sequence)
    config = RunConfig(max_calls=2, max_attempts=1, min_request_interval=0)
    event = probe.guided.execute_initial(
        probe.task(),
        probe.make_provider(CONFIG, "completion-guided-v1"),
        config,
        Budget(config),
        settings=AgentConfig(max_steps=2, max_model_calls=2),
    )
    assert event["decision"]["status"] != "completed"
    assert event["decision"]["reason"] == "FINAL_ACTION_REQUIRED"
    assert len(event["tool_calls"]) == 1


def test_guided_chain_is_frozen_and_independently_audited(tmp_path, monkeypatch):
    root = tmp_path / "guided"
    public = probe.make_provider(CONFIG, "completion-guided-v1").public()
    probe.prepare(root, public, initial_protocol="completion-guided-v1")
    assert probe.read(root / "plan.json")["initial_protocol"] == "completion-guided-v1"
    sent = opener(monkeypatch, actions())
    fast_budget(monkeypatch)
    result = probe.execute(root, CONFIG)
    assert result["chain_gate_passed"] is True
    assert probe.audit(root, root / "recheck") == result
    assert sent[0]["messages"][0]["content"] == probe.guided.system()
    assert len(sent) == 2


@pytest.mark.parametrize("failure", ["unread", "extra", "quote", "tool", "review"])
def test_guidance_does_not_relax_evidence_or_force_review_to_completed(
    tmp_path, monkeypatch, failure
):
    root = tmp_path / "guided"
    probe.prepare(
        root,
        probe.make_provider(CONFIG, "completion-guided-v1").public(),
        initial_protocol="completion-guided-v1",
    )
    sequence = actions()
    if failure == "unread":
        sequence = sequence[1:]
    elif failure == "extra":
        sequence[1]["answer"]["citations"][0]["end"] = 56
    elif failure == "quote":
        sequence[1]["answer"]["citations"][0]["quote"] = "Not in this source."
    elif failure == "tool":
        sequence = [
            {"kind": "tool", "request": {"operation": "run_shell", "command": "fake"}}
        ]
    else:
        sequence[1] = {"kind": "review", "reason": "An unresolved interpretation gap."}
    opener(monkeypatch, sequence)
    fast_budget(monkeypatch)
    result = probe.execute(root, CONFIG)
    assert result["chain_gate_passed"] is False
    assert result["decision_status"] == (
        "needs_review" if failure == "review" else "failed"
    )


def test_mismatched_guided_profile_rejected_before_preparation(tmp_path):
    root = tmp_path / "not-prepared"
    with pytest.raises(ValueError, match="provider and initial protocol differ"):
        probe.prepare(
            root,
            NativeActionProvider(CONFIG).public(),
            initial_protocol="completion-guided-v1",
        )
    assert not root.exists()


def staged_sequence():
    return [
        {"kind": "tool", "request": {"operation": "read_document", "start": 0}},
        actions()[1],
    ]


def prepare_staged(tmp_path):
    root = tmp_path / "staged"
    probe.prepare(
        root,
        probe.make_provider(CONFIG, "source-staged-v1").public(),
        initial_protocol="source-staged-v1",
    )
    return root


def test_staged_full_read_switches_local_and_wire_schema(tmp_path, monkeypatch):
    from app.verification import staged_actions as staged
    from app.verification.provider import native_action_options

    root = prepare_staged(tmp_path)
    sent = opener(monkeypatch, staged_sequence())
    fast_budget(monkeypatch)
    result = probe.execute(root, CONFIG)
    assert result["chain_gate_passed"] and result["tool_calls"] == 1
    assert len(sent) == 2
    for body, stage in zip(sent, ("evidence", "decision"), strict=True):
        control = json.loads(body["messages"][-1]["content"])["controller"]
        assert control["action_stage"] == stage
        assert (
            body["tools"]
            == native_action_options(staged.SCHEMAS[stage].json_schema())["tools"]
        )
    assert probe.audit(root, root / "recheck") == result
    assert len(sent) == 2


@pytest.mark.parametrize(
    "failure", ["early_decision", "late_tool", "extra", "quote", "illegal", "review"]
)
def test_staged_gates_and_review_are_preserved(tmp_path, monkeypatch, failure):
    root = prepare_staged(tmp_path)
    sequence = staged_sequence()
    if failure == "early_decision":
        sequence = sequence[1:]
    elif failure == "late_tool":
        sequence[1] = actions()[0]
    elif failure == "extra":
        sequence[1]["answer"]["citations"][0]["start"] = 0
    elif failure == "quote":
        sequence[1]["answer"]["citations"][0]["quote"] = "Invented permission."
    elif failure == "illegal":
        sequence[0]["request"] = {"operation": "run_shell", "command": "fake"}
        sequence = sequence[:1]
    else:
        sequence[1] = {
            "kind": "review",
            "reason": "The actor interpretation remains unresolved.",
        }
    sent = opener(monkeypatch, sequence)
    fast_budget(monkeypatch)
    result = probe.execute(root, CONFIG)
    assert not result["chain_gate_passed"]
    assert result["decision_status"] == (
        "needs_review" if failure == "review" else "failed"
    )
    assert result["tool_calls"] == (
        0 if failure in {"early_decision", "illegal"} else 1
    )
    assert len(sent) == len(sequence)
    assert probe.audit(root, root / "recheck") == result


def test_staged_partial_read_does_not_unlock_decision(tmp_path, monkeypatch):
    root = prepare_staged(tmp_path)
    sequence = [
        {"kind": "tool", "request": {"operation": "read_spans", "span_ids": [0]}},
        {"kind": "review", "reason": "Full document coverage is missing."},
    ]
    sent = opener(monkeypatch, sequence)
    fast_budget(monkeypatch)
    result = probe.execute(root, CONFIG)
    assert result["decision_status"] == "needs_review"
    assert all(
        json.loads(b["messages"][-1]["content"])["controller"]["action_stage"]
        == "evidence"
        for b in sent
    )


def test_full_document_coverage_includes_gaps_and_partial_spans():
    from app.verification.tools import DocumentTools, ToolLimits

    session = DocumentTools(probe.task(), ToolLimits())
    assert not session.has_observed_full_document
    session.execute({"operation": "read_spans", "span_ids": [0, 1]})
    assert all(c.valid for c in session.check_span_visibility((0, 1)))
    assert (
        not session.has_observed_full_document
    )  # Source newline is also part of text.
    session.execute({"operation": "read_document", "start": 0, "length": 50})
    assert not session.has_observed_full_document
    session.execute({"operation": "read_document", "start": 50, "length": 51})
    assert session.has_observed_full_document


def test_staged_last_response_review_with_partial_coverage(monkeypatch):
    from app.verification import staged_actions as staged
    from app.verification.agent import AgentConfig
    from app.verification.baseline import Budget, RunConfig

    config = RunConfig(max_calls=2, max_attempts=1)
    sent = opener(
        monkeypatch,
        [
            {"kind": "tool", "request": {"operation": "read_spans", "span_ids": [0]}},
            {
                "kind": "review",
                "reason": "Missing scope from the rest of the document.",
            },
        ],
    )
    event = staged.execute_initial(
        probe.task(),
        probe.make_provider(CONFIG, "source-staged-v1"),
        config,
        Budget(config),
        settings=AgentConfig(max_steps=2, max_model_calls=2),
    )
    assert event["decision"]["status"] == "needs_review"
    assert event["control_events"][-1]["action_stage"] == "decision"
    assert event["control_events"][-1]["remaining_case_model_calls"] == 1
    assert len(sent) == 2


def test_unregistered_or_unknown_stage_rejected_before_network(monkeypatch):
    from app.verification import staged_actions as staged
    from app.verification.provider import ProviderError

    sent = opener(monkeypatch, [])
    messages = [{"role": "system", "content": staged.system()}]
    with pytest.raises(ProviderError, match="UNKNOWN_ACTION_PROTOCOL"):
        NativeActionProvider(CONFIG).complete(messages, timeout=1, max_output_tokens=10)
    messages.append(
        {"role": "user", "content": '{"controller":{"action_stage":"invented"}}'}
    )
    with pytest.raises(ProviderError, match="UNKNOWN_ACTION_STAGE"):
        probe.make_provider(CONFIG, "source-staged-v1").complete(
            messages, timeout=1, max_output_tokens=10
        )
    assert sent == []


def test_staged_controller_tampering_rejected(tmp_path, monkeypatch):
    import sqlite3

    from app.verification.request_journal import fingerprint

    root = prepare_staged(tmp_path)
    opener(monkeypatch, staged_sequence())
    fast_budget(monkeypatch)
    probe.execute(root, CONFIG)
    with sqlite3.connect(root / "journal.sqlite3") as db:
        event = json.loads(db.execute("SELECT event FROM cases").fetchone()[0])
        event["control_events"][1]["action_stage"] = "evidence"
        db.execute(
            "UPDATE cases SET event=?,event_hash=?",
            (json.dumps(event), fingerprint(event)),
        )
    with pytest.raises(ValueError, match="stage control trace"):
        probe.audit(root, root / "tampered")


@pytest.mark.parametrize("budget_source", ["run", "tools"])
def test_staged_smaller_shared_budget_reserves_terminal_reply(
    monkeypatch, budget_source
):
    from app.verification import staged_actions as staged
    from app.verification.agent import AgentConfig
    from app.verification.baseline import Budget, RunConfig
    from app.verification.tools import ToolLimits

    config = RunConfig(max_calls=2 if budget_source == "run" else 6, max_attempts=1)
    settings = AgentConfig(
        max_steps=6,
        max_model_calls=6,
        tools=ToolLimits(max_calls=1 if budget_source == "tools" else 16),
    )
    opener(
        monkeypatch,
        [
            {"kind": "tool", "request": {"operation": "read_spans", "span_ids": [0]}},
            {"kind": "review", "reason": "Unobserved source remains."},
        ],
    )
    event = staged.execute_initial(
        probe.task(),
        probe.make_provider(CONFIG, "source-staged-v1"),
        config,
        Budget(config),
        settings=settings,
    )
    assert event["decision"]["status"] == "needs_review"
    assert event["control_events"][-1]["action_stage"] == "decision"
    staged.audit_stages(probe.task(), event, settings, config)


def coordinate_sequence(with_coordinates=True):
    sequence = staged_sequence()
    if with_coordinates:
        sequence[1]["answer"]["citations"][0].update(start=0, end=56)
    return sequence


def prepare_coordinates(tmp_path):
    root = tmp_path / "coordinates"
    name = "source-staged-coordinates-v1"
    probe.prepare(
        root, probe.make_provider(CONFIG, name).public(), initial_protocol=name
    )
    return root


@pytest.mark.parametrize("with_coordinates", [False, True])
def test_coordinates_optional_and_raw_action_retained(
    tmp_path, monkeypatch, with_coordinates
):
    import sqlite3

    root = prepare_coordinates(tmp_path)
    sequence = coordinate_sequence(with_coordinates)
    sent = opener(monkeypatch, sequence)
    fast_budget(monkeypatch)
    result = probe.execute(root, CONFIG)
    assert result["chain_gate_passed"]
    with sqlite3.connect(root / "journal.sqlite3") as db:
        event = json.loads(db.execute("SELECT event FROM cases").fetchone()[0])
    assert event["protocol_output"] == sequence[1]
    assert json.loads(event["attempts"][-1]["content"]) == sequence[1]
    assert bool(event["citation_position_checks"]) == with_coordinates
    assert all(c["valid"] for c in event["citation_position_checks"])
    assert probe.audit(root, root / "recheck") == result
    assert len(sent) == 2


@pytest.mark.parametrize(
    "failure",
    [
        "start_only",
        "end_only",
        "null",
        "bool",
        "float",
        "string",
        "negative",
        "reversed",
        "wrong_start",
        "wrong_end",
        "unknown_id",
        "quote",
        "unknown_field",
        "duplicate",
    ],
)
def test_coordinate_contract_rejects_invalid_citations(tmp_path, monkeypatch, failure):
    root = prepare_coordinates(tmp_path)
    sequence = coordinate_sequence()
    citation = sequence[1]["answer"]["citations"][0]
    if failure == "start_only":
        del citation["end"]
    elif failure == "end_only":
        del citation["start"]
    elif failure == "null":
        citation["start"] = None
    elif failure == "bool":
        citation["start"] = False
    elif failure == "float":
        citation["end"] = 56.0
    elif failure == "string":
        citation["end"] = "56"
    elif failure == "negative":
        citation["start"] = -1
    elif failure == "reversed":
        citation.update(start=56, end=56)
    elif failure == "wrong_start":
        citation["start"] = 1
    elif failure == "wrong_end":
        citation["end"] = 55
    elif failure == "unknown_id":
        citation["span_id"] = 99
    elif failure == "quote":
        citation["quote"] = "Invented source."
    elif failure == "unknown_field":
        citation["source_start"] = 0
    else:
        sequence[1]["answer"]["citations"].append(dict(citation))
    sent = opener(monkeypatch, sequence)
    fast_budget(monkeypatch)
    result = probe.execute(root, CONFIG)
    assert not result["chain_gate_passed"] and result["decision_status"] == "failed"
    assert result["tool_calls"] == 1 and len(sent) == 2
    assert probe.audit(root, root / "recheck") == result


def test_coordinate_metadata_cannot_establish_unread_evidence():
    from app.verification import coordinate_citations as coords
    from app.verification.tools import DocumentTools, ToolLimits

    task = probe.task()
    session = DocumentTools(task, ToolLimits())
    action = coords.INITIAL.validate_python(coordinate_sequence()[1])
    assert coords.position_checks(action, task)[0]["valid"]
    with pytest.raises(ValueError):
        coords.finish_initial(action, task, session)
    assert not session.has_observed_source


def test_coordinates_refer_to_full_span_not_quote_substring():
    from app.verification import coordinate_citations as coords
    from app.verification.tools import DocumentTools, ToolLimits

    task = probe.task()
    session = DocumentTools(task, ToolLimits())
    session.execute({"operation": "read_document", "start": 0})
    raw = coordinate_sequence()[1]
    citation = raw["answer"]["citations"][0]
    citation["quote"] = "may view"
    decision, output = coords.finish_initial(
        coords.INITIAL.validate_python(raw), task, session
    )
    assert decision.status == "completed" and output == raw
    citation.update(
        start=task.text.index("may view"),
        end=task.text.index("may view") + len("may view"),
    )
    with pytest.raises(ValueError, match="coordinates differ"):
        coords.finish_initial(coords.INITIAL.validate_python(raw), task, session)


def test_coordinate_review_and_absence_keep_original_gates():
    from app.verification import bound_adjudication as bound
    from app.verification import coordinate_citations as coords
    from app.verification.tools import DocumentTools, ToolLimits

    task = probe.task()
    session = DocumentTools(task, ToolLimits())
    review = {"kind": "review", "reason": "Unresolved interpretation."}
    assert coords.finish_initial(
        coords.INITIAL.validate_python(review), task, session
    ) == bound.finish_initial(bound.INITIAL.validate_python(review), task, session)
    absence = {
        "kind": "decision",
        "answer": {
            "outcome": "NotMentioned",
            "checked_span_ids": [0, 1],
            "reason": "The checked source was inspected.",
        },
    }
    with pytest.raises(ValueError):
        coords.finish_initial(coords.INITIAL.validate_python(absence), task, session)
    session.execute({"operation": "read_document", "start": 0})
    assert coords.finish_initial(
        coords.INITIAL.validate_python(absence), task, session
    ) == bound.finish_initial(bound.INITIAL.validate_python(absence), task, session)


def test_old_protocol_and_provider_do_not_accept_coordinate_extension(monkeypatch):
    from pydantic import ValidationError

    from app.verification import bound_adjudication as bound
    from app.verification import coordinate_citations as coords
    from app.verification import staged_actions as staged
    from app.verification.provider import ProviderError

    sent = opener(monkeypatch, [])
    for schema in (bound.INITIAL, staged.DECISION):
        with pytest.raises(ValidationError):
            schema.validate_python(coordinate_sequence()[1])
    with pytest.raises(ProviderError, match="UNKNOWN_ACTION_PROTOCOL"):
        probe.make_provider(CONFIG, "source-staged-v1").complete(
            [{"role": "system", "content": coords.system()}],
            timeout=1,
            max_output_tokens=10,
        )
    assert sent == []


def test_coordinate_audit_rejects_modified_position_check(tmp_path, monkeypatch):
    import sqlite3

    from app.verification.request_journal import fingerprint

    root = prepare_coordinates(tmp_path)
    opener(monkeypatch, coordinate_sequence())
    fast_budget(monkeypatch)
    probe.execute(root, CONFIG)
    with sqlite3.connect(root / "journal.sqlite3") as db:
        event = json.loads(db.execute("SELECT event FROM cases").fetchone()[0])
        event["citation_position_checks"][0]["expected_end"] += 1
        db.execute(
            "UPDATE cases SET event=?,event_hash=?",
            (json.dumps(event), fingerprint(event)),
        )
    with pytest.raises(ValueError, match="citation position audit"):
        probe.audit(root, root / "tampered")
