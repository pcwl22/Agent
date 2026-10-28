"""Supervisor routing and checkpoint recovery without an external provider."""
from __future__ import annotations

import uuid
import os

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END

from app.agent import ContractReviewAgent
from app.config import settings
from app.graph.workflow import next_agent


def test_supervisor_routes_each_agent_once_and_stops_on_terminal_error():
    assert next_agent({}) == "document_agent"
    assert next_agent({"completed_agents": ["document_agent"]}) == "clause_agent"
    assert next_agent({"completed_agents": ["document_agent", "clause_agent"]}) == "risk_agent"
    assert next_agent({"completed_agents": ["document_agent", "clause_agent", "risk_agent"]}) == "report_agent"
    assert next_agent({"completed_agents": ["document_agent"], "terminal": True}) == "report_agent"
    assert next_agent({"completed_agents": ["document_agent", "report_agent"], "terminal": True}) == END


def test_checkpoint_resumes_from_failed_risk_agent_without_repeating_document_or_clause(tmp_path, monkeypatch):
    path = tmp_path / "contract.txt"
    path.write_text("第一条 付款。双方应在十日内付款。", encoding="utf-8")
    agent = ContractReviewAgent()
    agent.llm_reviewer.review_clauses = lambda *_args, **_kwargs: ([], {"degraded": False})
    saver = InMemorySaver()
    graph = agent._build_workflow(checkpointer=saver)
    config = {"configurable": {"thread_id": f"job-{uuid.uuid4().hex}"}}
    counts = {"document": 0, "clause": 0, "risk": 0}
    original_parse = agent._stage_parse
    original_split = agent._stage_split
    original_rules = agent._stage_rules

    def parse(state):
        counts["document"] += 1
        return original_parse(state)

    def split(state):
        counts["clause"] += 1
        return original_split(state)

    def risk(state):
        counts["risk"] += 1
        if counts["risk"] == 1:
            raise TimeoutError("injected retryable failure")
        return original_rules(state)

    monkeypatch.setattr(agent, "_stage_parse", parse)
    monkeypatch.setattr(agent, "_stage_split", split)
    monkeypatch.setattr(agent, "_stage_rules", risk)
    initial = {
        "task_id": config["configurable"]["thread_id"],
        "tenant_id": "default", "file_path": str(path), "filename": path.name,
        "review_perspective": "neutral", "use_span_extraction": False,
    }
    with pytest.raises(TimeoutError):
        graph.invoke(initial, config)
    assert graph.get_state(config).next == ("risk_agent",)
    result = graph.invoke(None, config)
    assert result["report"].report_id.startswith("rpt-")
    assert result["report"].report_id.replace("-", "\\-") in result["report_markdown"]
    assert graph.get_state(config).values["report_markdown"] == result["report_markdown"]
    assert counts == {"document": 1, "clause": 1, "risk": 2}
    assert [item.step for item in result["trace"]][:4] == [
        "review_role", "parse", "split", "contract_type",
    ]


def test_local_checkpoint_resumes_across_agent_instances_and_reuses_completed_report(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "database_url", "")
    path = tmp_path / "contract.txt"
    path.write_text("第一条 付款。双方应在十日内付款。", encoding="utf-8")
    task_id = f"job-local-checkpoint-{uuid.uuid4().hex}"

    first = ContractReviewAgent()
    monkeypatch.setattr(first, "_stage_rules", lambda _state: (_ for _ in ()).throw(TimeoutError()))
    with pytest.raises(TimeoutError):
        first.review_task(task_id, str(path), path.name)

    resumed = ContractReviewAgent()
    monkeypatch.setattr(resumed, "_stage_parse", lambda _state: (_ for _ in ()).throw(AssertionError("parse reran")))
    monkeypatch.setattr(resumed, "_stage_split", lambda _state: (_ for _ in ()).throw(AssertionError("split reran")))
    report = resumed.review_task(task_id, str(path), path.name)
    assert [step.step for step in report.trace].count("parse") == 1
    assert [step.step for step in report.trace].count("split") == 1
    assert report.source_sha256

    # A completed checkpoint returns its persisted report without re-reading input.
    path.unlink()
    completed = ContractReviewAgent().review_task(task_id, str(path), path.name)
    assert completed.model_dump() == report.model_dump()


def test_postgres_checkpoint_resumes_across_agent_instances(tmp_path, monkeypatch):
    database_url = os.getenv("TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("Set TEST_DATABASE_URL to run durable checkpoint test")
    monkeypatch.setattr(settings, "database_url", database_url)
    path = tmp_path / "contract.txt"
    path.write_text("第一条 付款。双方应在十日内付款。", encoding="utf-8")
    task_id = f"job-checkpoint-{uuid.uuid4().hex}"

    first = ContractReviewAgent()
    first.llm_reviewer.review_clauses = lambda *_args, **_kwargs: ([], {"degraded": False})
    monkeypatch.setattr(first, "_stage_rules", lambda _state: (_ for _ in ()).throw(TimeoutError()))
    with pytest.raises(TimeoutError):
        first.review_task(task_id, str(path), path.name)

    resumed = ContractReviewAgent()
    resumed.llm_reviewer.review_clauses = lambda *_args, **_kwargs: ([], {"degraded": False})
    monkeypatch.setattr(resumed, "_stage_parse", lambda _state: (_ for _ in ()).throw(AssertionError("parse reran")))
    monkeypatch.setattr(resumed, "_stage_split", lambda _state: (_ for _ in ()).throw(AssertionError("split reran")))
    report = resumed.review_task(task_id, str(path), path.name)
    assert report.report_id.startswith("rpt-")
    assert [step.step for step in report.trace][:4] == [
        "review_role", "parse", "split", "contract_type",
    ]


def test_postgres_checkpoint_runtime_cannot_access_another_tenant_or_create_tables(tmp_path, monkeypatch):
    database_url = os.getenv("TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("Set TEST_DATABASE_URL for restricted checkpoint integration")
    import psycopg
    from app.graph.checkpoint import review_checkpointer

    monkeypatch.setattr(settings, "database_url", database_url)
    path = tmp_path / "tenant-contract.txt"
    path.write_text("第一条 付款。双方应在十日内付款。", encoding="utf-8")
    task_id = f"job-isolated-checkpoint-{uuid.uuid4().hex}"
    agent = ContractReviewAgent(tenant_id="checkpoint-tenant-a")
    agent.llm_reviewer.review_clauses = lambda *_args, **_kwargs: ([], {"degraded": False})
    agent.review_task(task_id, str(path), path.name)
    own_config = {"configurable": {"thread_id": f"checkpoint-tenant-a:{task_id}"}}
    with review_checkpointer("checkpoint-tenant-a") as saver:
        assert saver.get_tuple(own_config) is not None
        assert saver.conn.execute("SELECT current_user AS role").fetchone()["role"] == "contract_agent_runtime"
        assert not saver.conn.execute("SELECT has_schema_privilege(current_user, 'contract_checkpoints', 'CREATE') AS allowed").fetchone()["allowed"]
    with review_checkpointer("checkpoint-tenant-b") as saver:
        assert saver.get_tuple(own_config) is None
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            saver.conn.execute("INSERT INTO checkpoints(thread_id, checkpoint_id, checkpoint) VALUES (%s, %s, '{}'::jsonb)",
                               (f"checkpoint-tenant-a:{task_id}", uuid.uuid4().hex))
