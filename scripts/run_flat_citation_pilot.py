"""Freeze short gate + same six development tasks; plain JSON, no repairs/resends."""

import argparse
import json
import shutil
import sqlite3
import time
from dataclasses import asdict, replace
from itertools import pairwise
from pathlib import Path

from app.verification import flat_citations as flat
from app.verification import numbered_source as numbered
from app.verification import short_cohort
from app.verification import single_source as single
from app.verification import single_stream as stream
from app.verification import single_stream_json as stream_json
from app.verification import single_stream_low as stream_low
from app.verification.agent import AgentConfig
from app.verification.baseline import (
    Budget,
    RunConfig,
    digest,
    read_inputs,
    unique_json,
)
from app.verification.controller_comparison import (
    SERVICE_POLICY,
    ServiceBudget,
    circuit_trigger,
)
from app.verification.durable_runner import atomic_json
from app.verification.provider import (
    Completion,
    ProviderConfig,
    ProviderError,
)
from app.verification.request_journal import (
    JournalProvider,
    RequestJournal,
    fingerprint,
    writer_lock,
)
from eval.contract_nli.analyze_durable import accounting, require, validate_stage
from scripts.probe_direct_action_chain import WireTrace
from scripts.probe_direct_action_chain import task as smoke_task
from scripts.probe_provider_stability import SafeProvider
from scripts.verification_model_scope import policy

VERSION = "flat-citation-gated-six-case-pilot/v1"
PROJECT = Path(__file__).resolve().parents[1]
SOURCE = Path("artifacts/verification/scoped-fulltext-followups-20261012/site2")
ARM = "flat"
EXTRA_STOPS = {"CREDENTIAL_ECHO"}
PROTOCOLS = {
    flat.VERSION: flat,
    single.VERSION: single,
    stream.VERSION: stream,
    stream_json.VERSION: stream_json,
    stream_low.VERSION: stream_low,
    numbered.VERSION: numbered,
}
STREAM_PROTOCOLS = (stream, stream_json, stream_low, numbered)
EXTENDED_PROTOCOLS = (stream_json, stream_low, numbered)
LOW_PROTOCOLS = (stream_low, numbered)
SINGLE_MODELS = ("grok-4.3", "glm-5.3")
CANDIDATES = {
    flat.VERSION: ("grok-4.3",),
    single.VERSION: SINGLE_MODELS,
    stream.VERSION: ("glm-5.3",),
    stream_json.VERSION: ("glm-5.3",),
    stream_low.VERSION: ("glm-5.3",),
    numbered.VERSION: ("glm-5.3",),
}
EXTENDED_BUDGET = "extended-request-120s/v1"
OUTPUT_BUDGET = "extended-output-8192/v1"


def protocol_for(plan):
    name = plan.get("source_protocol", flat.VERSION)
    require(name in PROTOCOLS, "unknown frozen source protocol")
    return PROTOCOLS[name]


def read(path):
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_json)


def sources():
    paths = [
        *PROJECT.joinpath("app/verification").glob("*.py"),
        *PROJECT.joinpath("eval/contract_nli").glob("*.py"),
        Path(__file__),
        PROJECT / "scripts/run_single_source_pilot.py",
        PROJECT / "scripts/run_streaming_diagnostic.py",
        PROJECT / "scripts/run_short_numbered_baseline.py",
        PROJECT / "scripts/probe_direct_action_chain.py",
        PROJECT / "scripts/probe_provider_stability.py",
        PROJECT / "scripts/verification_model_scope.py",
        PROJECT / "requirements-verification.lock.txt",
    ]
    return {p.relative_to(PROJECT).as_posix(): digest(p) for p in sorted(paths)}


def prepare(
    root,
    source,
    profile,
    *,
    source_protocol=flat.VERSION,
    request_timeout=60,
    max_output_tokens=4096,
    short_cohort_record=None,
):
    require(source_protocol in PROTOCOLS, "unknown source protocol")
    protocol = PROTOCOLS[source_protocol]
    require(
        type(request_timeout) is int
        and request_timeout in (60, 120)
        and (request_timeout == 60 or protocol in EXTENDED_PROTOCOLS)
        and (protocol not in LOW_PROTOCOLS or request_timeout == 120),
        "120-second diagnostic requires JSON-only streaming protocol",
    )
    require(
        type(max_output_tokens) is int
        and max_output_tokens in (4096, 8192)
        and (
            max_output_tokens == 4096
            or protocol in LOW_PROTOCOLS
            and request_timeout == 120
        ),
        "8192-output diagnostic requires low streaming and120 budget",
    )
    require(
        protocol is not numbered or max_output_tokens == 8192,
        "numbered source requires8192 output",
    )
    require(
        short_cohort_record is None
        or protocol is numbered
        and request_timeout == 120
        and max_output_tokens == 8192,
        "short cohort requires numbered low/120/8192",
    )
    candidate_scope = policy(profile.model)
    require(
        profile.site == 2 and profile.model in CANDIDATES[source_protocol],
        "fixed site2 protocol candidate required",
    )
    require(not root.exists(), "choose a fresh directory")
    prior = read(source / "plan.json")
    require(
        digest(source / "plan.json") == read(source / "prepared.json")["plan_sha256"],
        "source plan changed",
    )
    catalog = read(source / "catalog.json")
    require(
        digest(source / "catalog.json") == prior["catalog_sha256"],
        "source catalog changed",
    )
    require(
        any(
            c["site"] == profile.site
            and c["status"] == "ok"
            and profile.model in c["models"]
            and c["endpoint"]
            == profile.endpoint.removesuffix("chat/completions") + "models"
            for c in catalog
        ),
        "fixed alias absent from recorded catalog",
    )
    require(
        digest(source / "inputs.jsonl") == prior["inputs_sha256"],
        "prior cohort changed",
    )
    dataset = Path(prior["dataset"])
    tasks = read_inputs(source / "inputs.jsonl")
    expected = [
        t for t in read_inputs(dataset / "inputs.jsonl") if t.document_id == "13"
    ][:6]
    require(
        len(tasks) == 6
        and tasks == expected
        and prior["case_ids"] == [t.case_id for t in tasks],
        "same six development tasks required",
    )
    require(
        digest(dataset / "manifest.json") == prior["dataset_manifest_sha256"]
        and digest(dataset / "inputs.jsonl") == prior["source_inputs_sha256"],
        "dataset changed",
    )
    if short_cohort_record is not None:
        tasks = short_cohort.validate_record(
            short_cohort_record, dataset, model=profile.model, protocol=source_protocol
        )
    root.mkdir(parents=True)
    (root / "wire").mkdir()
    (root / "inputs.jsonl").write_text(
        "".join(t.model_dump_json() + "\n" for t in [smoke_task(), *tasks]),
        encoding="utf-8",
    )
    config = RunConfig(
        concurrency=1,
        max_attempts=1,
        max_rate_limit_events=1,
        min_request_interval=10,
        request_timeout=60,
        max_output_tokens=max_output_tokens,
        max_calls=7,
        max_seconds=600,
    )
    config.validate()
    if protocol in STREAM_PROTOCOLS:
        config = replace(config, max_calls=2, max_seconds=180)
    if request_timeout == 120:
        config = replace(config, request_timeout=120, max_seconds=300)
    if short_cohort_record is not None:
        config = replace(config, max_calls=7, max_seconds=1200)
    config.validate()
    settings = AgentConfig(
        max_steps=1,
        max_model_calls=1,
        max_seconds=150 if request_timeout == 120 else 120,
    )
    plan = {
        "schema_version": VERSION,
        "sources": sources(),
        "provider": protocol.FlatCitationProvider(profile).public(),
        "candidate_scope": candidate_scope,
        "source_root": str(source.resolve()),
        "source_plan_sha256": digest(source / "plan.json"),
        "source_inputs_sha256": digest(source / "inputs.jsonl"),
        "source_catalog_sha256": digest(source / "catalog.json"),
        "dataset": str(dataset.resolve()),
        "dataset_manifest_sha256": prior["dataset_manifest_sha256"],
        "dataset_inputs_sha256": prior["source_inputs_sha256"],
        "gold_sha256": prior["gold_sha256"],
        "inputs_sha256": digest(root / "inputs.jsonl"),
        "case_ids": [t.case_id for t in [smoke_task(), *tasks]],
        "config": asdict(config),
        "settings": settings.model_dump(mode="json"),
        "service_policy": SERVICE_POLICY,
        "short_gate": "completed Entailment with evidence_span_ids=[0], full source observed and valid raw flat citations; no evaluator gold",
        "selection": "One original synthetic protocol gate then the unchanged first six input-order hypotheses of previously observed dev document13. Gold closed through collection.",
        "execution": "All seven tasks frozen before first inference; one sequential request per task, spacing >=10s, no retry, repair, alias rotation or resume. Failed short gate prevents public cases. First429/fatalHTTP/credential echo, three service errors in last5 or unknown interruption stops trailing work.",
        "limitations": "New single-Agent protocol/transport prompt, not a controlled multi-Agent effect comparison. One previously observed development document, no Contradiction gold or holdout. Exact quotes establish source identity, not entailment or evidence completeness. Requested aliases do not authenticate upstream identity. No price assumption.",
    }
    if source_protocol != flat.VERSION:
        plan["source_protocol"] = source_protocol
        plan["execution"] += (
            " Complete original submitted once in disjoint numbered source segments; original span identities and exact local read receipts retained."
            if protocol is numbered
            else " Original document submitted once with boundary-only span index; exact local read receipts remain in the journal."
        )
    if max_output_tokens == 8192:
        plan["output_budget"] = OUTPUT_BUDGET
        plan["execution"] += (
            " Explicit8192 maximum output, unchanged request/case/batch deadlines and call limit."
        )
    if protocol in STREAM_PROTOCOLS:
        plan["planned_case_ids"] = plan["case_ids"][:2]
        plan["execution"] += (
            " Diagnostic only: original short gate then first input-order public hypothesis. At most two calls. Other five public cases are unplanned and retained as unexecuted, not semantic observations."
        )
    if request_timeout == 120:
        plan["diagnostic_budget"] = EXTENDED_BUDGET
        plan["execution"] += (
            " Explicit extended diagnostic: request deadline120s, case deadline150s "
            "to include local preparation, batch deadline300s; same maximum two calls."
        )
    if short_cohort_record is not None:
        plan["cohort_protocol"] = short_cohort.VERSION
        plan["short_cohort_record"] = str(short_cohort_record.resolve())
        plan["short_cohort_record_sha256"] = digest(short_cohort_record)
        plan["planned_case_ids"] = plan["case_ids"]
        plan["selection"] = (
            "Length-only: first3 input-order prepared dev documents <=6000 chars, first2 hypotheses each. Bound to the previously proposed record; no gold/model-success screening."
        )
        plan["execution"] = (
            "All7 tasks frozen; original short gate then6 public tasks, concurrency1, spacing>=10s, one attempt, 120s request/150s case/1200s batch, max7 calls, max8192 output. Original HTTP/service/credential/interruption stops, no retry/rotation/resume. Complete numbered source and exact local reads retained."
        )
        plan["limitations"] = (
            "Three length-scoped prepared development documents, not heldout or long-document ability. No controlled presentation/latency gain or multi-Agent benefit. Original long failure remains untouched. Exact source quotes do not prove semantic support/completeness; aliases/effort/upstream identity unverified, price unknown."
        )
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
    require(
        plan["schema_version"] == VERSION
        and digest(root / "plan.json") == read(root / "prepared.json")["plan_sha256"],
        "frozen plan changed",
    )
    require(
        all(digest(root / "code" / n) == sha for n, sha in plan["sources"].items()),
        "frozen code changed",
    )
    require(not current or sources() == plan["sources"], "current sources changed")
    require(
        plan["candidate_scope"] == policy(plan["provider"]["requested_model"]),
        "model scope changed",
    )
    public = plan["provider"]
    protocol = protocol_for(plan)
    require(
        public["site"] == 2
        and public["requested_model"] in CANDIDATES[protocol.VERSION],
        "frozen candidate outside protocol scope",
    )
    require(
        protocol.FlatCitationProvider(
            ProviderConfig(
                public["endpoint"],
                public["requested_model"],
                "audit-placeholder",
                public["site"],
            )
        ).public()
        == public,
        "transport/prompt changed",
    )
    source, dataset = Path(plan["source_root"]), Path(plan["dataset"])
    for path, key in (
        (source / "plan.json", "source_plan_sha256"),
        (source / "inputs.jsonl", "source_inputs_sha256"),
        (source / "catalog.json", "source_catalog_sha256"),
        (dataset / "manifest.json", "dataset_manifest_sha256"),
        (dataset / "inputs.jsonl", "dataset_inputs_sha256"),
        (root / "inputs.jsonl", "inputs_sha256"),
    ):
        require(digest(path) == plan[key], "frozen input binding changed")
    tasks = read_inputs(root / "inputs.jsonl")
    short = plan.get("cohort_protocol") == short_cohort.VERSION
    if short:
        require(protocol is numbered, "short cohort protocol changed")
        require(
            plan["config"]["concurrency"] == 1
            and plan["config"]["max_attempts"] == 1
            and plan["config"]["min_request_interval"] == 10
            and plan["settings"]["max_model_calls"] == 1,
            "short cohort dispatch budget changed",
        )
        selection_path = Path(plan["short_cohort_record"])
        require(
            digest(selection_path) == plan["short_cohort_record_sha256"],
            "short cohort record changed",
        )
        expected_public = short_cohort.validate_record(
            selection_path,
            dataset,
            model=public["requested_model"],
            protocol=protocol.VERSION,
        )
    else:
        require(
            not any(
                k in plan
                for k in (
                    "cohort_protocol",
                    "short_cohort_record",
                    "short_cohort_record_sha256",
                )
            ),
            "unexpected cohort protocol",
        )
        expected_public = read_inputs(source / "inputs.jsonl")
    require(
        tasks == [smoke_task(), *expected_public]
        and [t.case_id for t in tasks] == plan["case_ids"]
        and len(tasks) == 7,
        "cohort changed",
    )
    if protocol in STREAM_PROTOCOLS:
        extended = plan.get("diagnostic_budget") == EXTENDED_BUDGET
        require(
            plan.get("planned_case_ids")
            == (plan["case_ids"] if short else plan["case_ids"][:2])
            and plan["config"]["max_calls"] == (7 if short else 2)
            and (
                protocol in EXTENDED_PROTOCOLS
                and extended
                or "diagnostic_budget" not in plan
            )
            and (protocol not in LOW_PROTOCOLS or extended)
            and plan["config"]["max_seconds"]
            == (1200 if short else 300 if extended else 180)
            and plan["config"]["request_timeout"] == (120 if extended else 60)
            and plan["settings"]["max_seconds"] == (150 if extended else 120),
            "stream diagnostic schedule changed",
        )
    else:
        require("planned_case_ids" not in plan, "unexpected partial schedule")
        require("diagnostic_budget" not in plan, "unexpected diagnostic budget")
    output_extended = plan.get("output_budget") == OUTPUT_BUDGET
    require(
        plan["config"]["max_output_tokens"] == (8192 if output_extended else 4096)
        and (
            protocol in LOW_PROTOCOLS
            and plan.get("diagnostic_budget") == EXTENDED_BUDGET
            and output_extended
            or "output_budget" not in plan
        ),
        "frozen output budget changed",
    )
    require(
        protocol is not numbered or output_extended,
        "numbered source requires8192 output",
    )
    return plan


def gate(event):
    return (
        event["decision"]["status"] == "completed"
        and event["decision"]["label"] == "Entailment"
        and event["decision"]["evidence_span_ids"] == [0]
        and event["source_preparation"] is not None
        and event["source_preparation"]["controller_source_view"][
            "full_source_coverage"
        ]
    )


def execute(root, profile, factory=None):
    with writer_lock(root / "writer.lock"):
        plan = validate(root, current=True)
        protocol = protocol_for(plan)
        require(
            protocol.FlatCitationProvider(profile).public() == plan["provider"],
            "profile changed",
        )
        require(
            not (root / "collection.json").exists()
            and not (root / "journal.sqlite3").exists(),
            "already started; never resend",
        )
        config, settings = (
            RunConfig(**plan["config"]),
            AgentConfig.model_validate(plan["settings"]),
        )
        journal = RequestJournal(
            root / "journal.sqlite3", {"plan_sha256": digest(root / "plan.json")}
        )
        budget = ServiceBudget(config, journal, ARM)
        state = {
            "status": "running",
            "reason": None,
            "plan_sha256": digest(root / "plan.json"),
            "completed": [],
        }
        atomic_json(root / "collection.json", state)
        started = time.monotonic()
        try:
            for index, task in enumerate(
                read_inputs(root / "inputs.jsonl")[
                    : len(plan.get("planned_case_ids", plan["case_ids"]))
                ]
            ):
                validate(root, current=True)
                if time.monotonic() - started >= config.max_seconds:
                    state.update(status="stopped", reason="BATCH_DEADLINE")
                    break
                budget.case(task.case_id)
                trace = WireTrace(root, journal)
                client = protocol.FlatCitationProvider(
                    profile,
                    observer=trace.observe,
                    wire_observer=trace.bind,
                    **({"factory": factory} if factory is not None else {}),
                )
                print(
                    json.dumps(
                        {
                            "case_id": task.case_id,
                            "phase": "start",
                            "model": profile.model,
                        }
                    ),
                    flush=True,
                )
                event = protocol.execute_initial(
                    task,
                    JournalProvider(SafeProvider(client, [profile.api_key]), budget),
                    config,
                    budget,
                    settings=settings,
                )
                journal.save_event(ARM, task.case_id, event)
                state["completed"].append(task.case_id)
                if event["decision"]["reason"] in EXTRA_STOPS:
                    budget.abort(event["decision"]["reason"])
                if budget.abort_code:
                    state.update(status="stopped", reason=budget.abort_code)
                elif index == 0 and not gate(event):
                    state.update(status="stopped", reason="SHORT_PROTOCOL_GATE_FAILED")
                atomic_json(root / "collection.json", state)
                print(
                    json.dumps(
                        {
                            "case_id": task.case_id,
                            "status": event["decision"]["status"],
                            "reason": event["decision"]["reason"]
                            if event["decision"]["status"] != "completed"
                            else None,
                            "stop": state["reason"],
                        }
                    ),
                    flush=True,
                )
                if state["status"] == "stopped":
                    break
            if state["status"] == "running":
                state["status"] = "finished"
        except BaseException:
            state.update(status="interrupted", reason="EXECUTION_INTERRUPTED")
            raise
        finally:
            state.update(
                accounting=journal.accounting(),
                elapsed_seconds=time.monotonic() - started,
            )
            atomic_json(root / "collection.json", state)
            journal.close()
    return state


def stop_for(receipts):
    receipt = receipts[-1]
    code = receipt["code"] if receipt["kind"] == "error" else None
    return (
        "RATE_LIMIT_CIRCUIT_OPEN"
        if code == "HTTP_429"
        else code
        if code
        in {
            "HTTP_400",
            "HTTP_401",
            "HTTP_402",
            "HTTP_403",
            "HTTP_404",
            "HTTP_422",
            *EXTRA_STOPS,
        }
        else "SERVICE_ERROR_CIRCUIT_OPEN"
        if circuit_trigger(receipts)
        else None
    )


def audit(root, output):
    require(not output.exists(), "choose a fresh audit directory")
    with writer_lock(root / "writer.lock"):
        plan, state = validate(root), read(root / "collection.json")
        short = plan.get("cohort_protocol") == short_cohort.VERSION
        protocol = protocol_for(plan)
        require(
            state["status"] in {"finished", "stopped"}
            and state["plan_sha256"] == digest(root / "plan.json"),
            "incomplete collection",
        )
        with sqlite3.connect(
            (root / "journal.sqlite3").resolve().as_uri() + "?mode=ro", uri=True
        ) as db:
            db.row_factory = sqlite3.Row
            require(
                json.loads(
                    db.execute(
                        "SELECT value FROM meta WHERE key='identity'"
                    ).fetchone()[0]
                )
                == {"plan_sha256": digest(root / "plan.json")},
                "journal identity changed",
            )
            requests = [
                dict(r)
                for r in db.execute("SELECT * FROM requests ORDER BY sent_at,rowid")
            ]
            cases = [dict(r) for r in db.execute("SELECT * FROM cases ORDER BY rowid")]
            arms = [dict(r) for r in db.execute("SELECT * FROM arms")]
            stages = [dict(r) for r in db.execute("SELECT * FROM stages")]
        require(len(arms) == 1 and arms[0]["name"] == ARM, "unexpected arms")
        for row in requests:
            row["payload"] = (
                json.loads(row["receipt"], object_pairs_hook=unique_json)
                if row["receipt"]
                else None
            )
            require(
                row["state"] == "done"
                and fingerprint(row["payload"]) == row["receipt_hash"],
                "unknown inflight or changed receipt",
            )
        totals = accounting(requests)
        require(
            totals == state["accounting"] and totals["unknown_inflight"] == 0,
            "accounting changed",
        )
        tasks = read_inputs(root / "inputs.jsonl")
        planned_ids = plan.get("planned_case_ids", plan["case_ids"])
        require(
            state["completed"]
            == [c["case_id"] for c in cases]
            == planned_ids[: len(cases)]
            and 0 < len(cases) <= len(planned_ids)
            and (state["status"] != "finished" or len(cases) == len(planned_ids)),
            "collection order differs",
        )
        config, settings = (
            RunConfig(**plan["config"]),
            AgentConfig.model_validate(plan["settings"]),
        )
        require(
            len(requests) <= config.max_calls
            and all(
                b["sent_at"] - a["sent_at"] >= config.min_request_interval - 0.1
                for a, b in pairwise(requests)
            ),
            "request spacing or count exceeded",
        )
        require(
            len(stages) == len(cases)
            and {(s["arm"], s["case_id"], s["stage"]) for s in stages}
            == {(ARM, c["case_id"], fingerprint(protocol.system())) for c in cases},
            "stage identities differ",
        )
        stage_map = {s["case_id"]: s for s in stages}
        stats, predictions, receipts = [], [], []
        smoke_passed = False
        expected_stop = None
        for index, case in enumerate(cases):
            task = tasks[index]
            require(case["arm"] == ARM, "unexpected case arm")
            event = json.loads(case["event"], object_pairs_hook=unique_json)
            require(fingerprint(event) == case["event_hash"], "terminal event changed")
            rows = [r for r in requests if r["case_id"] == task.case_id]
            require(
                len(rows) == len(event["attempts"]) <= 1, "case request count differs"
            )
            validate_stage(
                task,
                event,
                rows,
                protocol.system(),
                settings,
                config,
                source_audit=protocol.audit_stages if protocol is not flat else None,
            )
            if protocol is flat:
                protocol.audit_stages(task, event, settings, config)
            receipt = rows[0]["payload"] if rows else None
            prompt = None
            if rows:
                row = rows[0]
                require(
                    row["arm"] == ARM
                    and row["position"] == 0
                    and row["stage"] == fingerprint(protocol.system()),
                    "request identity differs",
                )
                require(
                    0 < row["timeout"] <= config.request_timeout
                    and row["sent_at"]
                    >= stage_map[task.case_id]["started"]
                    >= arms[0]["started"]
                    and row["sent_at"] + row["timeout"]
                    <= min(
                        arms[0]["started"] + config.max_seconds,
                        stage_map[task.case_id]["started"] + settings.max_seconds,
                    )
                    + 0.1,
                    "request deadline differs",
                )
                prompt = next(
                    (
                        event["transcript"][:n]
                        for n in range(1, len(event["transcript"]) + 1)
                        if fingerprint(
                            {
                                "messages": event["transcript"][:n],
                                "max_output_tokens": config.max_output_tokens,
                            }
                        )
                        == row["request_hash"]
                    ),
                    None,
                )
                require(prompt is not None, "prompt unavailable")
                target = (
                    root / "wire" / fingerprint([ARM, task.case_id, row["stage"], 0])
                )
                wire, phases = (
                    read(target.with_suffix(".json")),
                    read(target.with_suffix(".events.json")),
                )
                expected_binding = protocol.binding(
                    prompt, row["timeout"], config.max_output_tokens
                )
                require(
                    wire
                    == {
                        "identity": [ARM, task.case_id, row["stage"], 0],
                        "binding": expected_binding,
                        "binding_sha256": fingerprint(wire["binding"]),
                    },
                    "plain JSON wire binding differs",
                )
                require(
                    expected_binding["wire_size_estimate"]
                    <= plan["provider"]["transport"]["context_byte_limit"],
                    "wire context exceeds budget",
                )
                require(
                    phases[0]["event"] == "request_started"
                    and (
                        phases[-1]["event"] == "decoded"
                        if receipt["kind"] == "completion"
                        else (
                            phases[-1].get("error_code") == receipt["code"]
                            or receipt["code"] == "CREDENTIAL_ECHO"
                            and phases[-1]["event"] == "decoded"
                        )
                    ),
                    "transport phases differ",
                )
                if protocol in STREAM_PROTOCOLS:
                    protocol.audit_transport(phases, receipt)
                receipts.append(receipt)
                expected_stop = stop_for(receipts)

            class Replay:
                def complete(
                    self,
                    sent,
                    *,
                    timeout,
                    max_output_tokens,
                    prompt=prompt,
                    receipt=receipt,
                ):
                    require(
                        sent == prompt
                        and max_output_tokens == config.max_output_tokens
                        and receipt is not None,
                        "raw replay prompt differs",
                    )
                    if receipt["kind"] == "error":
                        raise ProviderError(
                            receipt["code"],
                            retryable=receipt["retryable"],
                            retry_after=receipt["retry_after"],
                        )
                    return Completion(**receipt["completion"])

            replay_config = replace(config, min_request_interval=0)
            replay_budget = Budget(replay_config)
            if receipt is None:
                reason = event["decision"]["reason"]
                require(
                    reason
                    in {
                        "RUN_DEADLINE",
                        "CASE_DEADLINE",
                        "CONTEXT_PREFLIGHT_EXCEEDED",
                        "CASE_TOKEN_BUDGET",
                    },
                    "unproven preflight failure",
                )
                if reason in {"RUN_DEADLINE", "CASE_DEADLINE"}:
                    require(
                        state["elapsed_seconds"]
                        >= (
                            config.max_seconds
                            if reason == "RUN_DEADLINE"
                            else settings.max_seconds
                        )
                        - 0.1,
                        "unproven deadline",
                    )
                    replay_budget.reserve = lambda *a, reason=reason, **k: (
                        False,
                        reason,
                    )
            replay = protocol.execute_initial(
                task, Replay(), replay_config, replay_budget, settings=settings
            )
            for key in (
                "decision",
                "protocol_output",
                "citation_position_checks",
                "source_preparation",
                "tool_calls",
                "tool_events",
                "control_events",
                "final_evidence_checks",
                "parameter_repairs",
                "steps",
                "reserved_tokens",
                "model_calls",
            ):
                require(
                    replay[key] == event[key], f"raw protocol replay differs: {key}"
                )
            if index == 0:
                smoke_passed = gate(event)
                expected_stop = expected_stop or (
                    None if smoke_passed else "SHORT_PROTOCOL_GATE_FAILED"
                )
            else:
                require(smoke_passed, "public tasks executed after failed short gate")
                predictions.append(event["decision"])
            require(
                not expected_stop
                or index == len(cases) - 1
                and state["status"] == "stopped"
                and state["reason"] == expected_stop,
                "continued after stop",
            )
            stats.append(
                {
                    "case_id": task.case_id,
                    "scope": "synthetic" if index == 0 else "public-dev",
                    "decision": event["decision"],
                    "full_source_observed": event["source_preparation"][
                        "controller_source_view"
                    ]["full_source_coverage"]
                    if event["source_preparation"]
                    else False,
                    "citation_position_checks": event["citation_position_checks"],
                    "raw_flat_action": event["protocol_output"],
                    "usage": receipt.get("completion", {}).get("usage")
                    if receipt
                    else None,
                }
            )
        require(
            len(requests)
            == sum(c["case_id"] == r["case_id"] for c in cases for r in requests)
            and len(list((root / "wire").glob("*.json"))) == 2 * len(requests),
            "unlinked requests or wire records",
        )
        if state["status"] == "stopped":
            require(
                state["reason"] == expected_stop
                or state["reason"] == "BATCH_DEADLINE"
                and state["elapsed_seconds"] >= config.max_seconds - 0.1,
                "unproven stop",
            )
        else:
            require(
                state["reason"] is None and expected_stop is None,
                "finished stop mismatch",
            )
        require(
            arms[0]["abort"]
            == (
                expected_stop
                if expected_stop not in {None, "SHORT_PROTOCOL_GATE_FAILED"}
                else ""
            ),
            "journal circuit mismatch",
        )
        # Only the evaluator opens gold, after all raw events are independently replayed.
        from app.verification.models import GoldLabel
        from eval.contract_nli.score import read_jsonl
        from eval.contract_nli.scoring import score_predictions

        dataset = Path(plan["dataset"])
        require(digest(dataset / "gold.jsonl") == plan["gold_sha256"], "gold changed")
        gold = [
            GoldLabel.model_validate(r)
            for r in read_jsonl(dataset / "gold.jsonl")
            if r["case_id"] in plan["case_ids"][1:]
        ]
        require(
            len(gold) == 6 and all(g.split == "dev" for g in gold),
            "gold cohort changed",
        )
        score = score_predictions(tasks[1:], gold, predictions)
        summary = {
            "schema_version": VERSION + "/audit",
            "plan_sha256": digest(root / "plan.json"),
            "auditor_sha256": digest(Path(__file__)),
            "status": state["status"],
            "reason": state["reason"],
            "provider": plan["provider"],
            "source_protocol": protocol.VERSION,
            "planned_public_cases": len(planned_ids) - 1,
            "smoke_gate_passed": smoke_passed,
            "public_cases_collected": len(predictions),
            "public_completed": score["metrics"]["completed"],
            "label_correct": sum(c["label_correct"] for c in score["cases"]),
            "joint_exact_correct": sum(c["joint_exact"] for c in score["cases"]),
            "metrics": score["metrics"],
            "public_full_source_coverage_cases": sum(
                s["full_source_observed"] for s in stats[1:]
            ),
            "accounting": totals,
            "metadata_requests": 0,
            "amount": None,
            "role_effect_evaluation_available": False,
            **(
                {
                    "cohort_protocol": plan["cohort_protocol"],
                    "role_comparison_gate_passed": smoke_passed
                    and score["metrics"]["completed"] == 6,
                }
                if short
                else {}
            ),
            "api_calls_in_audit": 0,
            "limitations": plan["limitations"],
        }
        output.mkdir(parents=True)
        shutil.copy2(Path(__file__), output / "auditor.py")
        atomic_json(output / "score.json", score)
        atomic_json(output / "requests.json", stats)
        atomic_json(output / "summary.json", summary)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("prepare", "execute", "audit"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--source", type=Path, default=SOURCE)
    parser.add_argument("--env-file", type=Path, default=Path(".env"))
    parser.add_argument("--audit-output", type=Path)
    args = parser.parse_args()
    if args.phase == "audit":
        require(args.audit_output is not None, "audit output required")
        result = audit(args.output, args.audit_output)
    else:
        profile = ProviderConfig.from_env(args.env_file, model="grok-4.3", site=2)
        policy(profile.model)
        result = (
            prepare(args.output, args.source, profile)
            if args.phase == "prepare"
            else execute(args.output, profile)
        )
        if args.phase == "prepare":
            result = {
                "prepared": True,
                "max_calls": result["config"]["max_calls"],
                "api_calls": 0,
            }
    print(json.dumps(result, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
