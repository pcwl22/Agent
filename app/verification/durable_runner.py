"""Opt-in v5/v5.1 paired runner with durable requests and immutable case receipts."""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from dataclasses import asdict
from importlib import metadata
from pathlib import Path

from app.verification.adjudication import (
    AdjudicationConfig,
    adjudication_profile,
    execute_adjudicated,
)
from app.verification.baseline import RunConfig, digest, read_inputs, snapshot_code
from app.verification.bound_adjudication import execute_initial, initial_profile
from app.verification.controller_comparison import (
    DEFAULT_ORDER,
    SERVICE_POLICY,
    SPECS,
    ServiceBudget,
    validate_order,
)
from app.verification.controller_comparison import VERSION as COMPARISON_VERSION
from app.verification.provider import ChatProvider, ProviderConfig
from app.verification.request_journal import (
    JournalBlocked,
    JournalBudget,
    JournalProvider,
    RequestJournal,
    fingerprint,
    writer_lock,
)


def atomic_json(path, value):
    temporary = path.with_suffix(".tmp")
    with temporary.open("w", encoding="utf-8", newline="\n") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)


def run_durable(
    inputs,
    output,
    *,
    provider,
    public_provider,
    config,
    settings,
    document_ids,
    resume=False,
    controller="strict",
    comparison_order=None,
    case_ids=None,
):
    config.validate()
    if controller not in {"strict", "reliable", "compare"}:
        raise ValueError("unknown controller")
    comparison = controller == "compare"
    if not comparison and (comparison_order is not None or case_ids is not None):
        raise ValueError(
            "custom order and hypothesis subset require comparison protocol"
        )
    order = (
        validate_order(DEFAULT_ORDER if comparison_order is None else comparison_order)
        if comparison
        else ("initial", "self", "reviewer")
    )
    specs = SPECS if comparison else {a: (controller, a) for a in order}
    from app.verification.reliable_adjudication import (
        VERSION,
        execute_reliable,
        reliable_profile,
    )

    if config.concurrency != 1 or config.max_rate_limit_events != 1:
        raise ValueError("durable runs require single concurrency and first-429 stop")
    source_hash = digest(inputs)
    tasks = read_inputs(inputs)
    if digest(inputs) != source_hash:
        raise ValueError("input changed while reading")
    if (
        not document_ids
        or len(set(document_ids)) != len(document_ids)
        or not set(document_ids) <= {t.document_id for t in tasks}
    ):
        raise ValueError("choose distinct known complete document IDs")
    tasks = [t for t in tasks if t.document_id in document_ids]
    if case_ids is not None:
        selected = set(case_ids)
        if (
            not case_ids
            or len(selected) != len(case_ids)
            or not selected <= {t.case_id for t in tasks}
        ):
            raise ValueError("select distinct known hypotheses from selected documents")
        tasks = [t for t in tasks if t.case_id in selected]
        if [t.case_id for t in tasks] != list(case_ids):
            raise ValueError("hypothesis subset must retain source order")
    initial = initial_profile(settings.initial)
    identity = {
        "schema_version": "durable-paired/v4"
        if comparison
        else "durable-paired/v3"
        if controller == "reliable"
        else "durable-paired/v2",
        **({"controller": VERSION} if controller == "reliable" else {}),
        **(
            {
                "controller": COMPARISON_VERSION,
                "order": list(order),
                "service_policy": SERVICE_POLICY,
                "cohort_policy": "fixed-hypothesis-subset"
                if case_ids is not None
                else "complete-documents",
            }
            if comparison
            else {}
        ),
        "source_inputs_sha256": source_hash,
        "selected_inputs_sha256": fingerprint(
            [t.model_dump(mode="json") for t in tasks]
        ),
        "case_ids": [t.case_id for t in tasks],
        "document_ids": list(document_ids),
        "provider": public_provider,
        "config": asdict(config),
        "profiles": {
            "initial": initial,
            **{
                a: reliable_profile(specs[a][1], settings, initial)
                if specs[a][0] == "reliable"
                else adjudication_profile(specs[a][1], settings, "v5.1", initial)
                for a in order[1:]
            },
        },
        "sources": {p.name: digest(p) for p in Path(__file__).parent.glob("*.py")},
        "runtime": {
            "python": sys.version,
            "packages": {
                name: metadata.version(name) for name in ("pydantic", "python-dotenv")
            },
            "lock_sha256": digest(
                Path(__file__).resolve().parents[2]
                / "requirements-verification.lock.txt"
            ),
        },
        "recovery_policy": "replay stored replies without network; block unknown inflight; completed cases immutable; downtime counts against original run/stage wall deadlines; first 429 sticky across arms and restarts",
        "accounting": "SQLite receipts are authoritative for actual requests, timing and usage; reconstructed case events include replayed requests, so never sum them as new requests",
        "evaluation_note": "new runtime protocol, not a continuation of earlier frozen experiments; public development only",
    }
    if resume != output.exists():
        raise ValueError("new run requires a new directory; recovery requires --resume")
    output.mkdir(parents=True, exist_ok=True)
    with writer_lock(output / "writer.lock"):
        if resume:
            if (
                not (output / "journal.sqlite3").exists()
                or not (output / "protocol.json").exists()
            ):
                raise JournalBlocked("MISSING_RECOVERY_METADATA")
            if (
                json.loads((output / "protocol.json").read_text(encoding="utf-8"))
                != identity
            ):
                raise JournalBlocked("JOURNAL_IDENTITY_CHANGED")
        else:
            snapshot_code(output)
            atomic_json(output / "protocol.json", identity)
        journal = RequestJournal(output / "journal.sqlite3", identity)
        status, reason = "running", None
        try:
            journal.check_inflight()
            stopped = journal.db.execute(
                "SELECT abort FROM arms WHERE abort!='' LIMIT 1"
            ).fetchone()
            if stopped:
                status, reason = "stopped", stopped[0]
            else:
                for arm in order:
                    if (
                        digest(inputs) != source_hash
                        or {
                            p.name: digest(p)
                            for p in Path(__file__).parent.glob("*.py")
                        }
                        != identity["sources"]
                    ):
                        raise JournalBlocked("INPUT_OR_SOURCE_CHANGED")
                    budget = (ServiceBudget if comparison else JournalBudget)(
                        config, journal, arm
                    )
                    for task in tasks:
                        if journal.event(arm, task.case_id) is not None:
                            continue
                        if time.monotonic() - budget.started >= config.max_seconds:
                            budget.abort("RUN_DEADLINE")
                            status, reason = "stopped", budget.abort_code
                            break
                        budget.case(task.case_id)
                        transport = JournalProvider(provider, budget)
                        if arm == "initial":
                            event = execute_initial(
                                task,
                                transport,
                                config,
                                budget,
                                settings=settings.initial,
                            )
                        else:
                            draft = journal.event("initial", task.case_id)
                            if draft is None:
                                raise JournalBlocked("MISSING_INITIAL_RECEIPT")
                            branch = (
                                execute_reliable
                                if specs[arm][0] == "reliable"
                                else execute_adjudicated
                            )
                            event = branch(
                                task,
                                transport,
                                config,
                                budget,
                                settings=settings,
                                mode=specs[arm][1],
                                initial=draft,
                                **(
                                    {}
                                    if specs[arm][0] == "reliable"
                                    else {"version": "v5.1"}
                                ),
                            )
                        known = journal.db.execute(
                            "SELECT COUNT(*) FROM requests WHERE arm=? AND case_id=? AND state='done'",
                            (arm, task.case_id),
                        ).fetchone()[0]
                        if known != len(budget.consumed):
                            raise JournalBlocked("REPLAY_TERMINATED_EARLY")
                        event["durable_recovery"] = {
                            "replayed_requests": budget.replayed,
                            "new_requests": known - budget.replayed,
                        }
                        journal.save_event(arm, task.case_id, event)
                        if budget.abort_code:
                            status, reason = "stopped", budget.abort_code
                            break
                    if status == "stopped":
                        break
                if status == "running":
                    status = "finished"
        except JournalBlocked as exc:
            status, reason = "blocked", str(exc)
        except BaseException:
            status, reason = "interrupted", "EXECUTION_INTERRUPTED"
            raise
        finally:
            try:
                summary = {
                    "schema_version": "durable-paired-summary/v1",
                    "protocol_sha256": digest(output / "protocol.json"),
                    "status": status,
                    "reason": reason,
                    "accounting": journal.accounting(),
                    "arms": {},
                }
                for arm in order:
                    events = [journal.event(arm, t.case_id) for t in tasks]
                    found = [e for e in events if e is not None]
                    directory = output / arm
                    directory.mkdir(exist_ok=True)
                    for filename, rows in [
                        ("events", found),
                        ("predictions", [e["decision"] for e in found]),
                    ]:
                        temporary = directory / (filename + ".tmp")
                        temporary.write_text(
                            "".join(
                                json.dumps(r, ensure_ascii=False) + "\n" for r in rows
                            ),
                            encoding="utf-8",
                        )
                        os.replace(temporary, directory / (filename + ".jsonl"))
                    summary["arms"][arm] = {
                        "persisted_cases": len(found),
                        "unrun_case_ids": [
                            t.case_id
                            for t, e in zip(tasks, events, strict=True)
                            if e is None
                        ],
                    }
                atomic_json(output / "experiment.json", summary)
            finally:
                journal.close()
        return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--document-ids", nargs="+", required=True)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument(
        "--controller", choices=("strict", "reliable", "compare"), default="strict"
    )
    parser.add_argument("--env-file", type=Path, default=Path(".env"))
    parser.add_argument("--case-ids", nargs="+")
    parser.add_argument("--comparison-order", nargs="+")
    parser.add_argument("--site", type=int, required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--max-calls", type=int, default=340)
    parser.add_argument("--max-seconds", type=float, default=5400)
    parser.add_argument("--min-request-interval", type=float, default=6)
    args = parser.parse_args()
    provider = ProviderConfig.from_env(args.env_file, site=args.site, model=args.model)
    result = run_durable(
        args.inputs,
        args.output,
        provider=ChatProvider(provider),
        public_provider=provider.public(),
        config=RunConfig(
            concurrency=1,
            max_rate_limit_events=1,
            max_calls=args.max_calls,
            max_seconds=args.max_seconds,
            min_request_interval=args.min_request_interval,
            request_timeout=60,
            max_output_tokens=4096,
        ),
        settings=AdjudicationConfig(),
        document_ids=tuple(args.document_ids),
        resume=args.resume,
        controller=args.controller,
        case_ids=args.case_ids,
        comparison_order=args.comparison_order,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["status"] == "finished" else 2


if __name__ == "__main__":
    raise SystemExit(main())
