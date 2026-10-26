"""Frozen single-Agent native-action smoke gate; isolated profile, no inference gold."""

import argparse
import hashlib
import json
import shutil
import sqlite3
from dataclasses import asdict
from pathlib import Path
from urllib.parse import urlsplit

from app.verification import bound_adjudication as bound
from app.verification import completion_guidance as guided
from app.verification import controller_coverage as covered
from app.verification import coordinate_citations as coordinates
from app.verification import staged_actions as staged
from app.verification.agent import AgentConfig
from app.verification.baseline import RunConfig, digest
from app.verification.controller_comparison import ServiceBudget
from app.verification.durable_runner import atomic_json
from app.verification.models import EvidenceSpan, VerificationInput
from app.verification.native_actions import NativeActionProvider
from app.verification.provider import (
    NATIVE_DIAGNOSTICS_VERSION,
    native_rejection_reasons,
)
from app.verification.request_journal import (
    JournalProvider,
    RequestJournal,
    fingerprint,
    writer_lock,
)
from eval.contract_nli.analyze_durable import accounting, require, validate_stage
from scripts.check_direct_provider import load
from scripts.probe_provider_stability import SafeProvider
from scripts.verification_model_scope import policy as model_policy
from scripts.verification_model_scope import rejection as model_rejection

VERSION = "direct-action-chain/v1"
PROJECT = Path(__file__).resolve().parents[1]
INITIAL_PROTOCOLS = {
    "bound-v5": bound,
    "completion-guided-v1": guided,
    "source-staged-v1": staged,
    "source-staged-coordinates-v1": coordinates,
    "controller-covered-v1": covered,
}


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def sources():
    paths = [
        *PROJECT.joinpath("app/verification").glob("*.py"),
        *PROJECT.joinpath("eval/contract_nli").glob("*.py"),
        Path(__file__),
        PROJECT / "scripts/check_direct_provider.py",
        PROJECT / "scripts/probe_provider_stability.py",
        PROJECT / "scripts/verification_model_scope.py",
        PROJECT / "requirements-verification.lock.txt",
    ]
    return {p.relative_to(PROJECT).as_posix(): digest(p) for p in sorted(paths)}


def task():
    lines = [
        "Employees on Project Amber may view the project records.",
        "Outsiders must not view the project records.",
    ]
    text = "\n".join(lines)
    return VerificationInput(
        case_id="action-smoke:amber:1",
        document_id="synthetic-amber",
        hypothesis_id="1",
        hypothesis="Employees on Project Amber may view the project records.",
        text=text,
        spans=(
            EvidenceSpan(span_id=0, start=0, end=len(lines[0])),
            EvidenceSpan(span_id=1, start=len(lines[0]) + 1, end=len(text)),
        ),
        source_url="urn:agent:original-synthetic:amber:v1",
        document_sha256=hashlib.sha256(text.encode()).hexdigest(),
    )


def compatibility(public_provider):
    if urlsplit(public_provider["endpoint"]).hostname == "api.deepseek.com":
        return {
            "native_probe_supported": False,
            "error_code": "DEEPSEEK_NATIVE_ADAPTER_REQUIRED",
            "api_calls": 0,
        }
    return {"native_probe_supported": True, "inference_verified": False}


def make_provider(config, initial_protocol="bound-v5", **kwargs):
    require(initial_protocol in INITIAL_PROTOCOLS, "unknown initial protocol")
    factory = {
        "bound-v5": NativeActionProvider,
        "completion-guided-v1": guided.CompletionGuidedProvider,
        "source-staged-v1": staged.StagedActionProvider,
        "source-staged-coordinates-v1": coordinates.CoordinateActionProvider,
        "controller-covered-v1": covered.ControllerCoverageProvider,
    }[initial_protocol]
    return factory(config, **kwargs)


def prepare(
    root,
    public_provider,
    *,
    initial_protocol="bound-v5",
    verification_task=None,
    candidate_scope=None,
):
    require(initial_protocol in INITIAL_PROTOCOLS, "unknown initial protocol")
    require(
        (
            initial_protocol == "bound-v5"
            and "initial_prompt_protocol" not in public_provider.get("transport", {})
        )
        or (
            initial_protocol != "bound-v5"
            and public_provider.get("transport", {}).get("initial_prompt_protocol")
            == INITIAL_PROTOCOLS[initial_protocol].VERSION
        ),
        "provider and initial protocol differ",
    )
    require(
        compatibility(public_provider)["native_probe_supported"],
        "DeepSeek needs a dedicated native adapter before this probe",
    )
    require(not root.exists(), "choose a fresh probe directory")
    config = RunConfig(
        concurrency=1,
        max_attempts=1,
        max_rate_limit_events=1,
        max_calls=6,
        max_seconds=300,
        min_request_interval=10,
        request_timeout=60,
        max_output_tokens=1536,
    )
    settings = AgentConfig(max_steps=6, max_model_calls=6, max_seconds=240)
    plan = {
        "schema_version": VERSION,
        "provider": public_provider,
        "task": (verification_task or task()).model_dump(mode="json"),
        "config": asdict(config),
        "settings": settings.model_dump(mode="json"),
        "sources": sources(),
        "gate": "Completed locally validated decision after at least one successful source read; exact quotation and visibility gates retained. No semantic accuracy or role-effect claim.",
        "recovery": "No network resume or rerun in this probe. Preserve interrupted ledger and unknown inflight; reconcile before any independent new run.",
    }
    if initial_protocol != "bound-v5":
        plan["initial_protocol"] = initial_protocol
    if verification_task is not None:
        plan["task_scope"] = "public-contract-development"
    if candidate_scope is not None:
        require(
            candidate_scope == model_policy(public_provider["requested_model"]),
            "candidate scope differs",
        )
        plan["candidate_scope"] = candidate_scope
    root.mkdir(parents=True)
    (root / "wire").mkdir()
    for name in plan["sources"]:
        target = root / "code" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(PROJECT / name, target)
    atomic_json(root / "plan.json", plan)
    atomic_json(
        root / "prepared.json",
        {"plan_sha256": digest(root / "plan.json"), "api_calls": 0},
    )
    return plan


def validate(root, *, current=False):
    plan = read(root / "plan.json")
    require(plan["schema_version"] == VERSION, "unknown probe protocol")
    require(
        plan.get("initial_protocol", "bound-v5") in INITIAL_PROTOCOLS,
        "unknown initial protocol",
    )
    require(
        digest(root / "plan.json") == read(root / "prepared.json")["plan_sha256"],
        "frozen plan changed",
    )
    require(
        all(
            digest(root / "code" / name) == sha for name, sha in plan["sources"].items()
        ),
        "frozen source changed",
    )
    if current:
        require(
            sources() == plan["sources"], "current source differs from frozen probe"
        )
    return plan


class WireTrace:
    def __init__(self, root, journal):
        self.root, self.journal = root, journal
        self.active, self.events = None, []

    def bind(self, binding):
        rows = list(
            self.journal.db.execute("SELECT * FROM requests WHERE state='sent'")
        )
        require(len(rows) == 1, "wire binding needs exactly one pending request")
        row = rows[0]
        require(
            row["request_hash"] == binding["request_hash"]
            and row["timeout"] == binding["timeout"],
            "wire request differs",
        )
        identity = [row[k] for k in ("arm", "case_id", "stage", "position")]
        self.active = self.root / "wire" / fingerprint(identity)
        self.events = []
        require(
            not self.active.with_suffix(".json").exists(), "wire binding already exists"
        )
        atomic_json(
            self.active.with_suffix(".json"),
            {
                "identity": identity,
                "binding": binding,
                "binding_sha256": fingerprint(binding),
            },
        )

    def observe(self, event):
        require(self.active is not None, "missing active wire binding")
        self.events.append(event)
        atomic_json(self.active.with_suffix(".events.json"), self.events)

    def native(self, record):
        require(self.active is not None, "missing active native binding")
        atomic_json(self.active.with_suffix(".native.json"), record)


def execute(root, provider_config):
    require(
        compatibility(provider_config.public())["native_probe_supported"],
        "DeepSeek needs a dedicated native adapter before this probe",
    )
    with writer_lock(root / "writer.lock"):
        plan = validate(root, current=True)
        protocol_name = plan.get("initial_protocol", "bound-v5")
        protocol = INITIAL_PROTOCOLS[protocol_name]
        require(
            make_provider(provider_config, protocol_name).public() == plan["provider"],
            "profile differs from frozen provider",
        )
        require(
            not (root / "collection.json").exists()
            and not (root / "journal.sqlite3").exists(),
            "probe already started; never resend",
        )
        journal = RequestJournal(
            root / "journal.sqlite3", {"plan_sha256": digest(root / "plan.json")}
        )
        record = {"status": "running", "plan_sha256": digest(root / "plan.json")}
        atomic_json(root / "collection.json", record)
        try:
            trace = WireTrace(root, journal)
            client = make_provider(
                provider_config,
                protocol_name,
                observer=trace.observe,
                wire_observer=trace.bind,
                native_observer=trace.native,
            )
            config = RunConfig(**plan["config"])
            budget = ServiceBudget(config, journal, "initial")
            source = VerificationInput.model_validate(plan["task"])
            budget.case(source.case_id)
            event = protocol.execute_initial(
                source,
                JournalProvider(
                    SafeProvider(client, [provider_config.api_key]), budget
                ),
                config,
                budget,
                settings=AgentConfig.model_validate(plan["settings"]),
            )
            journal.save_event("initial", source.case_id, event)
            record.update(
                status="stopped" if budget.abort_code else "finished",
                reason=budget.abort_code or None,
            )
        except BaseException:
            record.update(status="interrupted", reason="EXECUTION_INTERRUPTED")
            raise
        finally:
            record["accounting"] = journal.accounting()
            atomic_json(root / "collection.json", record)
            journal.close()
    return audit(root, root / "analysis")


def audit(root, output):
    require(not output.exists(), "choose a fresh audit directory")
    plan = validate(root)
    protocol = INITIAL_PROTOCOLS[plan.get("initial_protocol", "bound-v5")]
    collection = read(root / "collection.json")
    require(
        collection["plan_sha256"] == digest(root / "plan.json"),
        "collection plan changed",
    )
    with (
        writer_lock(root / "writer.lock"),
        sqlite3.connect(
            (root / "journal.sqlite3").resolve().as_uri() + "?mode=ro", uri=True
        ) as db,
    ):
        db.row_factory = sqlite3.Row
        require(
            json.loads(
                db.execute("SELECT value FROM meta WHERE key='identity'").fetchone()[0]
            )
            == {"plan_sha256": digest(root / "plan.json")},
            "journal identity differs",
        )
        requests = [
            dict(r) for r in db.execute("SELECT * FROM requests ORDER BY sent_at,rowid")
        ]
        for row in requests:
            require(
                row["state"] in {"reserved", "sent", "done"}, "invalid request state"
            )
            row["payload"] = json.loads(row["receipt"]) if row["receipt"] else None
            if row["state"] == "done":
                require(
                    fingerprint(row["payload"]) == row["receipt_hash"],
                    "receipt changed",
                )
        totals = accounting(requests)
        require(totals == collection["accounting"], "collection accounting differs")
        require(
            totals["unknown_inflight"] == 0, "unknown inflight prevents completed audit"
        )
        require(
            collection["status"] in {"finished", "stopped"}, "collection is incomplete"
        )
        arms = db.execute("SELECT name,abort FROM arms").fetchall()
        require(
            len(arms) == 1 and arms[0]["name"] == "initial", "unexpected probe arms"
        )
        require(
            (
                collection["status"] == "stopped"
                and collection["reason"] == arms[0]["abort"]
                and bool(arms[0]["abort"])
            )
            or (
                collection["status"] == "finished"
                and not arms[0]["abort"]
                and collection["reason"] is None
            ),
            "collection stop differs from journal",
        )
        stored = db.execute("SELECT * FROM cases").fetchall()
        require(len(stored) == 1, "missing unique terminal case")
        event = json.loads(stored[0]["event"])
        require(fingerprint(event) == stored[0]["event_hash"], "case receipt changed")
        source = VerificationInput.model_validate(plan["task"])
        require(
            stored[0]["arm"] == "initial" and stored[0]["case_id"] == source.case_id,
            "case identity differs",
        )
        config = RunConfig(**plan["config"])
        session = validate_stage(
            source,
            event,
            requests,
            protocol.system("initial"),
            AgentConfig.model_validate(plan["settings"]),
            config,
        )
        require(len(requests) <= config.max_calls, "run call budget exceeded")
        is_staged = plan.get("initial_protocol") in {
            "source-staged-v1",
            "source-staged-coordinates-v1",
            "controller-covered-v1",
        }
        if is_staged:
            protocol.audit_stages(
                source, event, AgentConfig.model_validate(plan["settings"]), config
            )
        prefixes = (
            {
                fingerprint(
                    {
                        "messages": event["transcript"][:n],
                        "max_output_tokens": config.max_output_tokens,
                    }
                ): event["transcript"][:n]
                for n in range(1, len(event["transcript"]) + 1)
            }
            if is_staged
            else {}
        )
        native_count = 0
        for row in requests:
            require(
                row["arm"] == "initial" and row["case_id"] == source.case_id,
                "unexpected request identity",
            )
            require(
                row["stage"] == fingerprint(protocol.system("initial")),
                "unexpected request stage",
            )
            if row["state"] != "done":
                continue
            identity = [row[k] for k in ("arm", "case_id", "stage", "position")]
            base = root / "wire" / fingerprint(identity)
            wire = read(base.with_suffix(".json"))
            binding = wire["binding"]
            require(
                binding["system_sha256"]
                == hashlib.sha256(protocol.system("initial").encode()).hexdigest(),
                "wire system differs from initial prompt",
            )
            require(
                wire["identity"] == identity
                and fingerprint(binding) == wire["binding_sha256"],
                "wire binding changed",
            )
            require(
                binding["request_hash"] == row["request_hash"]
                and binding["timeout"] == row["timeout"],
                "wire journal differs",
            )
            require(
                binding["max_output_tokens"] == config.max_output_tokens,
                "output budget differs",
            )
            expected_schema_hash = (
                plan["provider"]["transport"]["phase_schema_registry"][
                    protocol.stage_in_prompt(prefixes[row["request_hash"]])
                ]
                if is_staged
                else plan["provider"]["transport"]["schema_registry"][
                    binding["system_sha256"]
                ]
            )
            require(
                binding["body_options_sha256"]
                == fingerprint(binding["body_options"])
                == expected_schema_hash,
                "wire schema differs",
            )
            require(
                binding["wire_size_estimate"]
                <= plan["provider"]["transport"]["context_byte_limit"],
                "wire context budget exceeded",
            )
            phases = read(base.with_suffix(".events.json"))
            require(phases[0]["event"] == "request_started", "missing request phase")
            payload = row["payload"]
            rejected = [p for p in phases if p["event"] == "native_rejected"]
            if plan["provider"]["transport"].get("native_rejection_diagnostics"):
                expected_rejected = (
                    payload["kind"] == "error"
                    and payload["code"] == "NATIVE_ACTION_REJECTED"
                )
                require(
                    len(rejected) == int(expected_rejected),
                    "native rejection diagnostic count differs",
                )
                if rejected:
                    diagnostic = rejected[0]
                    require(
                        set(diagnostic)
                        == {"event", "elapsed_ms", "version", "reasons", "structure"}
                        and diagnostic["version"] == NATIVE_DIAGNOSTICS_VERSION,
                        "native diagnostic fields differ",
                    )
                    structure = diagnostic["structure"]
                    fields = {
                        "finish_is_tool_calls",
                        "content_is_empty",
                        "calls_is_list",
                        "call_count",
                        "call_is_object",
                        "call_type_is_function",
                        "function_is_object",
                        "function_name_matches",
                        "arguments_is_string",
                    }
                    require(
                        set(structure) == fields
                        and all(
                            type(structure[k]) is bool for k in fields - {"call_count"}
                        )
                        and (
                            structure["call_count"] is None
                            or type(structure["call_count"]) is int
                            and structure["call_count"] >= 0
                        ),
                        "native diagnostic structure differs",
                    )
                    require(
                        diagnostic["reasons"] == native_rejection_reasons(structure)
                        and bool(diagnostic["reasons"]),
                        "native diagnostic reasons differ",
                    )
            if payload["kind"] == "completion":
                native = read(base.with_suffix(".native.json"))
                require(
                    native
                    == {
                        "function_name": "submit_contract_action",
                        "arguments": payload["completion"]["content"],
                        "wire_finish_reason": "tool_calls",
                        "normalized_finish_reason": "stop",
                        "tool_call_count": 1,
                    },
                    "native normalization differs",
                )
                require(
                    payload["completion"]["finish_reason"] == "stop"
                    and phases[-1]["event"] == "decoded",
                    "completion phase differs",
                )
                native_count += 1
            else:
                require(
                    phases[-1]["error_code"] == payload["code"]
                    and not base.with_suffix(".native.json").exists(),
                    "error phase differs",
                )
        require(
            len(list((root / "wire").glob("*.json")))
            == 2 * totals["recorded_requests"] + native_count,
            "unlinked wire records",
        )
        action = event["protocol_output"]
        if action is not None:
            require(
                json.loads(event["attempts"][-1]["content"]) == action,
                "terminal action differs",
            )
            decision, _ = getattr(protocol, "finish_initial", bound.finish_initial)(
                getattr(protocol, "INITIAL", bound.INITIAL).validate_python(action),
                source,
                session,
            )
            require(
                decision.model_dump(mode="json") == event["decision"],
                "decision reconstruction differs",
            )
        else:
            require(
                event["decision"]["status"] != "completed",
                "completed without validated action",
            )
        gate = (
            event["decision"]["status"] == "completed"
            and session.has_observed_source
            and bool(event["tool_calls"])
            and collection["status"] == "finished"
        )
        result = {
            "schema_version": VERSION + "/audit",
            "plan_sha256": digest(root / "plan.json"),
            "auditor_sha256": digest(Path(__file__)),
            "chain_gate_passed": gate,
            "decision_status": event["decision"]["status"],
            "reason": event["decision"]["reason"],
            "accounting": totals,
            "native_completions": native_count,
            "tool_calls": len(event["tool_calls"]),
            "api_calls_in_audit": 0,
            "limitations": (
                "One public development task; this audit establishes protocol integrity only. Semantic accuracy requires independent gold scoring. No multi-Agent effect measured."
                if plan.get("task_scope") == "public-contract-development"
                else "One original synthetic protocol smoke case; no semantic quality, long-context reliability or multi-Agent effect measured."
            )
            + " Requested schema and response model do not authenticate upstream identity or enforcement.",
        }
    output.mkdir()
    atomic_json(output / "summary.json", result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("check", "prepare", "execute", "audit"))
    parser.add_argument("--env-file", type=Path, default=Path(".env.direct.actions"))
    parser.add_argument("--output", type=Path)
    parser.add_argument("--audit-output", type=Path)
    parser.add_argument(
        "--initial-protocol", choices=tuple(INITIAL_PROTOCOLS), default="bound-v5"
    )
    args = parser.parse_args()
    if args.phase == "audit":
        if args.output is None or args.audit_output is None:
            parser.error("audit requires --output and --audit-output")
        result = audit(args.output, args.audit_output)
    else:
        config, readiness = load(args.env_file)
        if config and not compatibility(config.public())["native_probe_supported"]:
            print(json.dumps({**readiness, **compatibility(config.public())}))
            return 2
        if args.phase == "check" or config is None:
            print(json.dumps(readiness))
            return 0 if config else 2
        if args.output is None:
            parser.error("prepare/execute requires --output")
        try:
            candidate_scope = model_policy(config.model)
        except ValueError:
            print(json.dumps(model_rejection()))
            return 2
        if args.phase == "prepare":
            prepare(
                args.output,
                make_provider(config, args.initial_protocol).public(),
                initial_protocol=args.initial_protocol,
                candidate_scope=candidate_scope,
            )
            result = {"prepared": True, "api_calls": 0, "max_calls": 6}
        else:
            result = execute(args.output, config)
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result.get("chain_gate_passed", True) else 2


if __name__ == "__main__":
    raise SystemExit(main())
