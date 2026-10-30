"""Exercise binary format boundaries and reject misleading load evidence."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
import time
from urllib.error import HTTPError

import pytest
import yaml

from app.parser import extract_text_from_bytes
from scripts.load_documents import document_bytes
from scripts.load_evidence import validate_evidence
from scripts.load_scenarios import RepresentativeLoadVerification
from scripts.verify_load import parser, validate_args


@pytest.mark.parametrize("format_name", ["txt", "pdf", "docx"])
@pytest.mark.parametrize("clauses", [2, 60])
def test_real_binary_chinese_documents_survive_product_parser(format_name, clauses):
    text = "\n".join(
        f"第{i + 1}条 付款。甲方应在验收后十日内付款。乙方应交付软件。"
        for i in range(clauses)
    )
    data = document_bytes(text, format_name)
    extracted = extract_text_from_bytes(data, "sample." + format_name)
    assert "甲方" in extracted and "付款" in extracted
    assert f"第{clauses}条" in extracted
    assert extracted.count("乙方") == clauses


def evidence_fixture():
    origin = datetime(2026, 10, 30, tzinfo=timezone.utc)

    def stamp(seconds):
        return (origin + timedelta(seconds=seconds)).isoformat()

    jobs = [
        {
            "task_id": "a",
            "tenant_id": "tenant",
            "format": "pdf",
            "expected_attempts": 1,
            "reclaims": 1,
            "expected_status": "succeeded",
        }
    ]
    events = [
        {"phase": "started", "job_id": "a", "tenant_id": "tenant", "attempt": i}
        for i in (1, 2)
    ]
    events += [
        {
            "phase": "finished",
            "job_id": "a",
            "attempt": i,
            "status": "succeeded",
            "discarded": i == 1,
            "duration_ms": 2000,
        }
        for i in (2, 1)
    ]
    snapshot = {
        "tenants": {
            "tenant": {
                "jobs": [
                    {
                        "task_id": "a",
                        "status": "succeeded",
                        "attempts": 2,
                        "report_id": "r",
                        "enqueued_at": stamp(0),
                        "first_started_at": stamp(1),
                        "completed_at": stamp(4),
                        "cycle_attempts": 2,
                    }
                ],
                "reports": ["r"],
                "queue": {"queued": 0, "running": 0},
                "audits": [
                    {"action": "job.succeeded", "resource_id": "a", "detail": {}},
                    {
                        "action": "report.create",
                        "resource_id": "r",
                        "detail": {"job_id": "a"},
                    },
                ],
            }
        }
    }
    return jobs, events, snapshot


def test_safe_recomputation_is_separate_from_one_effective_report():
    jobs, events, snapshot = evidence_fixture()
    result = validate_evidence(jobs, events, snapshot)
    assert result["safe_reclaims"] == result["discarded_attempts"] == 1
    assert result["duplicate_effective_reports"] == result["lost_tasks"] == 0
    assert result["tenants"]["tenant"]["queue"]["p95_ms"] == 1000
    assert result["formats"]["pdf"]["completion"]["p95_ms"] == 4000


@pytest.mark.parametrize(
    "drift",
    [
        "lost",
        "foreign",
        "duplicate_start",
        "missing_finish",
        "duplicate_terminal",
        "orphan_report",
        "duplicate_audit",
        "missing_report_audit",
        "wrong_tenant",
        "extra_retry",
        "backwards",
        "unfinished",
    ],
)
def test_evidence_refuses_loss_duplicates_and_invalid_timelines(drift):
    jobs, events, snapshot = evidence_fixture()
    data = snapshot["tenants"]["tenant"]
    if drift == "lost":
        data["jobs"].clear()
    elif drift == "foreign":
        events.append({"job_id": "other", "phase": "started"})
    elif drift == "duplicate_start":
        events.append(deepcopy(events[0]))
    elif drift == "missing_finish":
        events.pop()
    elif drift == "duplicate_terminal":
        events[-1]["discarded"] = False
    elif drift == "orphan_report":
        data["reports"].append("orphan")
    elif drift == "duplicate_audit":
        data["audits"].append(deepcopy(data["audits"][0]))
    elif drift == "missing_report_audit":
        data["audits"].pop()
    elif drift == "wrong_tenant":
        events[0]["tenant_id"] = "foreign"
    elif drift == "extra_retry":
        jobs[0]["reclaims"] = 0
    elif drift == "backwards":
        data["jobs"][0]["completed_at"] = data["jobs"][0]["enqueued_at"]
    else:
        data["queue"]["running"] = 1
    with pytest.raises(RuntimeError):
        validate_evidence(jobs, events, snapshot)


def test_multiple_workers_use_separate_event_files_and_private_metrics(tmp_path):
    args = parser().parse_args(
        [
            "--output-dir",
            str(tmp_path),
            "--tenants",
            "10",
            "--workers",
            "4",
            "--batch-limits",
            "10",
        ]
    )
    run = RepresentativeLoadVerification(args)
    names = run.configure_workers(10, run.cases[10])
    config = yaml.safe_load(run.active_config.read_text(encoding="utf-8"))
    assert len(run.cases[10]) == 10
    assert len(set(names)) == 4
    for name in run.worker_services:
        worker = config["services"][name]
        assert "ports" not in worker
        assert worker["profiles"] == ["load-worker"]
        assert worker["environment"]["DATABASE_POOL_MAX_SIZE"] == "4"
        assert worker["volumes"][-1]["read_only"]
    credentials = config["services"]["backend"]["environment"][
        "APP_API_CREDENTIALS_JSON"
    ]
    assert len(json.loads(credentials)) == 10
    assert all(key not in credentials for key in run.keys.values())


def test_sustained_schedule_covers_all_tenants_and_formats(tmp_path):
    cli = parser()
    args = cli.parse_args(
        [
            "--output-dir",
            str(tmp_path),
            "--tenants",
            "10",
            "--batch-limits",
            "10",
            "--arrival-rate",
            "0.5",
            "--duration-seconds",
            "60",
            "--formats",
            "txt",
            "pdf",
            "docx",
        ]
    )
    validate_args(cli, args)
    run = RepresentativeLoadVerification(args)
    specs = run.specs(run.cases[10])
    assert len(specs) == 30
    assert len({s[0] for s in specs}) == 10
    assert {s[1].rsplit(".", 1)[1] for s in specs} == {"txt", "pdf", "docx"}


@pytest.mark.parametrize("failure", ["rejected", "uncertain"])
def test_admission_retains_contract_when_review_response_is_not_accepted(
    tmp_path, monkeypatch, failure
):
    run = RepresentativeLoadVerification(
        parser().parse_args(["--output-dir", str(tmp_path)])
    )
    calls = []

    def api(tenant, path, *args):
        calls.append(path)
        if path.endswith("/upload"):
            return {"contract_id": "uploaded"}
        if failure == "rejected":
            raise HTTPError("http://isolated", 429, "busy", {}, None)
        raise TimeoutError("response lost after potential commit")

    monkeypatch.setattr(run, "api", api)
    record = run.submit((run.cases[10][0], "long-0.txt", "第一条 付款。甲方付款。"))
    assert record["contract_id"] == "uploaded"
    assert not record["accepted"]
    assert len(calls) == 2  # Never resend a potentially committed admission.
    if failure == "rejected":
        assert record["http_status"] == 429
    else:
        assert record["uncertain"]


def test_sender_delay_is_reported_instead_of_assuming_offered_rate(
    tmp_path, monkeypatch
):
    run = RepresentativeLoadVerification(
        parser().parse_args(["--output-dir", str(tmp_path)])
    )
    monkeypatch.setattr(run, "submit", lambda spec: {"accepted": True})
    record = run.scheduled_submit(
        ("tenant", "short.txt", "text"), time.monotonic() - 2, 1
    )
    assert record["dispatch_lag_ms"] >= 999
    assert record["dispatched_offset_seconds"] >= 1.999


def test_database_pause_duration_excludes_fault_preparation(tmp_path, monkeypatch):
    args = parser().parse_args(
        [
            "--output-dir",
            str(tmp_path),
            "--fault",
            "database-outage",
            "--processing-delay",
            "3",
        ]
    )
    run = RepresentativeLoadVerification(args)
    clock = [0.0]
    commands = []
    monkeypatch.setattr("scripts.load_scenarios.time.monotonic", lambda: clock[0])
    monkeypatch.setattr(run, "api", lambda *args: {"status": "running", "attempts": 1})
    monkeypatch.setattr(run, "compose", lambda *args, **kwargs: b"isolated-container")

    def command(*args):
        commands.append(args)
        if args[1] == "pause":
            clock[0] += 2
        return b"true"

    monkeypatch.setattr(run, "command", command)
    case = {"jobs": [{"task_id": "a", "tenant_id": "tenant"}], "fault": {}}
    events = [
        {"phase": "review_ready", "attempt": 1, "job_id": "a", "worker": "worker"}
    ]
    assert not run.fault_tick(case, events)
    assert case["fault"]["monotonic"] == 2
    clock[0] = 4.9
    assert not run.fault_tick(case, events)
    assert not any(c[1] == "unpause" for c in commands)
    clock[0] = 5.1
    assert run.fault_tick(case, events)
    assert case["fault"]["phase"] == "completed"


def test_delayed_fault_reads_events_only_while_injection_needs_them(tmp_path, monkeypatch):
    args = parser().parse_args([
        "--output-dir", str(tmp_path), "--fault", "worker-restart",
        "--workers", "2", "--processing-delay", "3", "--arrival-rate", "0.5",
        "--duration-seconds", "120", "--fault-after-seconds", "60",
    ])
    validate_args(parser(), args)
    run = RepresentativeLoadVerification(args)
    reads = []
    monkeypatch.setattr(run, "events", lambda names: reads.append(names) or [])

    def tick(case, events):
        if case["fault"]:
            case["fault"]["phase"] = "completed"
            return True
        case["fault"].update(phase="paused", paused_at="timestamp")
        return False

    monkeypatch.setattr(run, "fault_tick", tick)
    case = {"fault": {}}
    for elapsed in range(60):
        assert not run.poll_fault(case, ["events"], elapsed)
    assert not reads
    assert not run.poll_fault(case, ["events"], 60)
    assert run.poll_fault(case, ["events"], 61)
    assert case["fault"]["trigger_elapsed_seconds"] == 60
    for elapsed in range(62, 3600):
        assert run.poll_fault(case, ["events"], elapsed)
    assert len(reads) == 2
    run.args.fault = "none"
    assert run.poll_fault({"fault": {}}, ["events"], 60)
    assert len(reads) == 2


@pytest.mark.parametrize("drift", ["none", "head", "manifest", "revision"])
def test_load_candidate_checks_schema_and_entire_source_identity(tmp_path, monkeypatch, drift):
    from alembic.config import Config
    from alembic.script import ScriptDirectory
    from scripts.verify_delivery import REPOSITORY

    run = RepresentativeLoadVerification(parser().parse_args(["--output-dir", str(tmp_path)]))
    before = {"head": "frozen", "manifest_sha256": "original", "files": {}}
    run.result["source"] = before
    after = {**before}
    if drift == "head":
        after["head"] = "different commit with identical files"
    elif drift == "manifest":
        after["manifest_sha256"] = "changed"
    expected = ScriptDirectory.from_config(Config(str(REPOSITORY / "alembic.ini"))).get_current_head()
    monkeypatch.setattr(run, "start_stack", lambda: None)
    monkeypatch.setattr(run, "compose", lambda *args, **kwargs: b"isolated-postgres")
    monkeypatch.setattr(run, "scenario", lambda *args: None)
    monkeypatch.setattr("scripts.load_scenarios.source_identity", lambda root: after)

    def command(*args, **kwargs):
        if args[:2] == ("docker", "info"):
            return b"{}"
        if args[-1] == "SHOW max_connections":
            return b"100"
        if args[-1] == "SELECT version_num FROM alembic_version":
            return ("outdated" if drift == "revision" else expected).encode()
        return b""

    monkeypatch.setattr(run, "command", command)
    if drift == "none":
        run.verify()
        assert run.result["source_unchanged"]
        assert run.result["database_revision"] == expected
    else:
        with pytest.raises(RuntimeError, match="schema differs|Source changed"):
            run.verify()


@pytest.mark.parametrize(
    "arguments",
    [
        ["--tenants", "2"],
        ["--workers", "9"],
        ["--arrival-rate", "nan"],
        ["--arrival-rate", "inf"],
        ["--arrival-rate", "-1"],
        ["--fault", "worker-restart", "--processing-delay", "3"],
        [
            "--fault",
            "database-outage",
            "--processing-delay",
            "3",
            "--fault-seconds",
            "8",
        ],
        ["--arrival-rate", "0.01"],
        ["--formats", "pdf", "pdf"],
        ["--fault-after-seconds", "nan"],
        ["--fault-after-seconds", "inf"],
        ["--fault-after-seconds", "-1"],
        ["--fault-after-seconds", "10", "--arrival-rate", "0.5"],
        ["--fault", "worker-restart", "--workers", "2", "--processing-delay", "3", "--fault-after-seconds", "10"],
        ["--fault", "worker-restart", "--workers", "2", "--processing-delay", "3", "--fault-after-seconds", "60", "--arrival-rate", "0.5", "--duration-seconds", "60"],
    ],
)
def test_cli_rejects_unmeasurable_or_unsafe_scenarios(arguments):
    cli = parser()
    with pytest.raises(SystemExit):
        validate_args(cli, cli.parse_args(arguments))
