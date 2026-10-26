"""Fresh scoped catalogs, frozen six-case full-text baseline and offline replay."""

import argparse
import json
import shutil
import sqlite3
import time
from dataclasses import asdict, replace
from itertools import pairwise
from pathlib import Path

from dotenv import dotenv_values

from app.verification.baseline import (
    Budget,
    RunConfig,
    digest,
    execute_task,
    read_inputs,
    unique_json,
)
from app.verification.controller_comparison import (
    SERVICE_POLICY,
    ServiceBudget,
    circuit_trigger,
)
from app.verification.durable_runner import atomic_json
from app.verification.prompt import messages, prompt_hash
from app.verification.provider import (
    ChatProvider,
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
from eval.contract_nli.analyze_durable import accounting, require
from scripts.probe_provider_stability import SafeProvider
from scripts.refresh_provider_catalog import fetch, identity
from scripts.verification_model_scope import policy
from scripts.verify_provider_models import endpoint_for

VERSION = "scoped-fulltext-six-case-pilot/v1"
PRIORITY = [
    (1, "qwen3.8-27b-262k"),
    (3, "deepseek-v4.1-flash"),
    (2, "glm-5.3"),
    (2, "grok-4.3"),
    (3, "gemini-3.1-pro"),
]
CATALOG_STOPS = {"HTTP_429", "CREDENTIAL_ECHO"}
EXTRA_STOPS = {"CREDENTIAL_ECHO"}


def read(path):
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_json)


def configured(env_file=Path(".env")):
    values = dotenv_values(env_file, interpolate=False)
    result = {}
    for site in sorted({s for s, _ in PRIORITY}):
        base, key = values.get(f"网站{site}_API_URL"), values.get(f"网站{site}_API_KEY")
        if base and key and base.strip() and key.strip():
            require(key.strip() not in base, "invalid endpoint")
            result[site] = ProviderConfig(
                endpoint_for(base.strip()), "catalog-only", key.strip(), site
            )
    return result


def sources():
    paths = [
        *Path("app/verification").glob("*.py"),
        *Path("eval/contract_nli").glob("*.py"),
        Path(__file__).relative_to(Path.cwd()),
        Path("scripts/refresh_provider_catalog.py"),
        Path("scripts/probe_provider_stability.py"),
        Path("scripts/verify_provider_models.py"),
        Path("scripts/verification_model_scope.py"),
        Path("requirements-verification.lock.txt"),
    ]
    return {p.as_posix(): digest(p) for p in sorted(paths)}


def catalog(root, profiles, fetcher=fetch):
    require(not root.exists(), "choose a fresh pilot directory")
    require(
        bool(profiles) and set(profiles) <= {s for s, _ in PRIORITY},
        "invalid configured sites",
    )
    for _, model in PRIORITY:
        policy(model)
    root.mkdir(parents=True)
    plan = {
        "schema_version": VERSION + "/catalog",
        "priority": PRIORITY,
        "providers": [identity(p) for _, p in sorted(profiles.items())],
        "sources": sources(),
        "policy": "One GET per fixed candidate site, no retries/redirects. First429/credential echo or unknown interruption prevents inference. No inference in this phase.",
    }
    for name in plan["sources"]:
        target = root / "code" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(name, target)
    atomic_json(root / "catalog-plan.json", plan)
    atomic_json(
        root / "catalog-prepared.json",
        {"plan_sha256": digest(root / "catalog-plan.json"), "inference_calls": 0},
    )
    state = {
        "status": "running",
        "reason": None,
        "active_site": None,
        "recorded_sites": 0,
        "inference_calls": 0,
    }
    results = []
    with writer_lock(root / "writer.lock"):
        try:
            for site, profile in sorted(profiles.items()):
                state["active_site"] = site
                atomic_json(root / "catalog-collection.json", state)
                receipt = fetcher(
                    profile, private_values=[p.api_key for p in profiles.values()]
                )
                results.append(receipt)
                state.update(active_site=None, recorded_sites=len(results))
                atomic_json(root / "catalog.json", results)
                print(
                    json.dumps(
                        {
                            "site": site,
                            "phase": "catalog",
                            "status": receipt["status"],
                            "model_count": len(receipt["models"]),
                            "error_code": receipt["error_code"],
                        }
                    ),
                    flush=True,
                )
                if receipt["error_code"] in CATALOG_STOPS:
                    state.update(status="stopped", reason=receipt["error_code"])
                    break
            if state["status"] == "running":
                state["status"] = "finished"
        except BaseException:
            state.update(status="interrupted", reason="UNKNOWN_CATALOG_INTERRUPTION")
            raise
        finally:
            atomic_json(root / "catalog-collection.json", state)
    return state


def validate_catalog(root, current=False):
    plan = read(root / "catalog-plan.json")
    require(
        plan["schema_version"] == VERSION + "/catalog"
        and digest(root / "catalog-plan.json")
        == read(root / "catalog-prepared.json")["plan_sha256"],
        "catalog plan changed",
    )
    require(plan["priority"] == [list(p) for p in PRIORITY], "priority changed")
    require(
        all(
            digest(root / "code" / name) == sha for name, sha in plan["sources"].items()
        ),
        "source snapshot changed",
    )
    if current:
        require(sources() == plan["sources"], "current sources changed")
    state = read(root / "catalog-collection.json")
    receipts = read(root / "catalog.json") if (root / "catalog.json").exists() else []
    require(
        state["recorded_sites"] == len(receipts)
        and [{"site": r["site"], "endpoint": r["endpoint"]} for r in receipts]
        == plan["providers"][: len(receipts)],
        "catalog receipt identity differs",
    )
    require(
        state["status"] != "finished" or len(receipts) == len(plan["providers"]),
        "unfinished catalog",
    )
    return plan


def prepare(root, dataset, profiles):
    catalog_plan = validate_catalog(root, current=True)
    require(
        read(root / "catalog-collection.json")["status"] == "finished",
        "catalog stop prevents inference",
    )
    require(not (root / "plan.json").exists(), "already prepared")
    require(
        [identity(p) for _, p in sorted(profiles.items())] == catalog_plan["providers"],
        "catalog providers changed",
    )
    receipts = {c["site"]: c for c in read(root / "catalog.json")}
    selected, excluded = [], []
    for site, model in PRIORITY:
        candidate_scope = policy(model)
        receipt = receipts.get(site)
        if (
            site not in profiles
            or not receipt
            or receipt["status"] != "ok"
            or model not in receipt["models"]
        ):
            excluded.append(
                {
                    "site": site,
                    "requested_model": model,
                    "reason": "not_in_successful_fresh_catalog",
                }
            )
            continue
        p = profiles[site]
        provider = ProviderConfig(p.endpoint, model, p.api_key, site)
        selected.append(
            {
                "arm": f"candidate-{len(selected):02d}",
                "provider": provider.public(),
                "candidate_scope": candidate_scope,
            }
        )
    require(bool(selected), "no exact scoped candidate available")
    manifest = read(dataset / "manifest.json")
    require(
        manifest["split"] == "dev"
        and digest(dataset / "inputs.jsonl") == manifest["inputs_sha256"],
        "input source differs",
    )
    tasks = [t for t in read_inputs(dataset / "inputs.jsonl") if t.document_id == "13"][
        :6
    ]
    require(
        len(tasks) == 6 and len({t.document_sha256 for t in tasks}) == 1,
        "six fixed development tasks required",
    )
    (root / "inputs.jsonl").write_text(
        "".join(t.model_dump_json() + "\n" for t in tasks), encoding="utf-8"
    )
    (root / "wire").mkdir()
    config = RunConfig(
        concurrency=1,
        max_attempts=1,
        max_rate_limit_events=1,
        min_request_interval=10,
        request_timeout=60,
        max_output_tokens=4096,
        max_calls=6 * len(selected),
        max_seconds=1800,
    )
    config.validate()
    plan = {
        "schema_version": VERSION,
        "candidates": selected,
        "excluded": excluded,
        "sources": catalog_plan["sources"],
        "catalog_plan_sha256": digest(root / "catalog-plan.json"),
        "catalog_sha256": digest(root / "catalog.json"),
        "dataset": str(dataset.resolve()),
        "dataset_manifest_sha256": digest(dataset / "manifest.json"),
        "source_inputs_sha256": manifest["inputs_sha256"],
        "gold_sha256": manifest["gold_sha256"],
        "inputs_sha256": digest(root / "inputs.jsonl"),
        "case_ids": [t.case_id for t in tasks],
        "document_characters": len(tasks[0].text),
        "prompt_sha256": prompt_hash(),
        "config": asdict(config),
        "service_policy": SERVICE_POLICY,
        "extra_stops": sorted(EXTRA_STOPS),
        "selection": "First six prepared input-order hypotheses for previously observed dev document13; no gold opened during selection or collection.",
        "execution": "Sequential candidate-major fixed cohort, one attempt, no output repair or alias rotation. Global request spacing, first429/fatalHTTP/credential echo or 3service errors in last5 receipts stops all trailing work. No inference resume/rerun; unknown inflight never resent.",
        "limitations": "Requested aliases do not authenticate upstream identity. One observed development contract, no holdout, repeated reliability, multi-Agent benefit or pricing claim. Flat label/span-ID baseline lacks the Agent's exact-quote and absence-investigation gates; protocol/transport/prompts differ.",
    }
    atomic_json(root / "plan.json", plan)
    atomic_json(
        root / "prepared.json",
        {"plan_sha256": digest(root / "plan.json"), "api_calls": 0},
    )
    return plan


def validate(root, current=False):
    catalog_plan = validate_catalog(root, current=current)
    plan = read(root / "plan.json")
    require(
        plan["schema_version"] == VERSION
        and digest(root / "plan.json") == read(root / "prepared.json")["plan_sha256"],
        "inference plan changed",
    )
    require(
        digest(root / "catalog-plan.json") == plan["catalog_plan_sha256"]
        and digest(root / "catalog.json") == plan["catalog_sha256"],
        "catalog binding changed",
    )
    require(
        plan["sources"] == catalog_plan["sources"]
        and prompt_hash() == plan["prompt_sha256"],
        "prompt/source changed",
    )
    dataset = Path(plan["dataset"])
    require(
        digest(dataset / "manifest.json") == plan["dataset_manifest_sha256"]
        and digest(dataset / "inputs.jsonl") == plan["source_inputs_sha256"],
        "source inputs changed",
    )
    require(
        digest(root / "inputs.jsonl") == plan["inputs_sha256"],
        "selected inputs changed",
    )
    tasks = read_inputs(root / "inputs.jsonl")
    expected = [
        t for t in read_inputs(dataset / "inputs.jsonl") if t.document_id == "13"
    ][:6]
    require(
        tasks == expected and [t.case_id for t in tasks] == plan["case_ids"],
        "cohort changed",
    )
    for row in plan["candidates"]:
        require(
            row["candidate_scope"] == policy(row["provider"]["requested_model"]),
            "model scope changed",
        )
    catalogs = {c["site"]: c for c in read(root / "catalog.json")}
    expected_candidates = []
    for site, model in PRIORITY:
        c = catalogs.get(site)
        if c and c["status"] == "ok" and model in c["models"]:
            expected_candidates.append(
                {
                    "arm": f"candidate-{len(expected_candidates):02d}",
                    "provider": {
                        "endpoint": c["endpoint"].removesuffix("models")
                        + "chat/completions",
                        "requested_model": model,
                        "site": site,
                    },
                    "candidate_scope": policy(model),
                }
            )
    require(
        plan["candidates"] == expected_candidates, "exact candidate selection differs"
    )
    return plan


def execute(root, profiles, factory=ChatProvider):
    with writer_lock(root / "writer.lock"):
        plan = validate(root, current=True)
        require(
            not (root / "collection.json").exists()
            and not (root / "journal.sqlite3").exists(),
            "already started; never resend",
        )
        chosen = {}
        for row in plan["candidates"]:
            public = row["provider"]
            p = profiles[public["site"]]
            profile = ProviderConfig(
                p.endpoint, public["requested_model"], p.api_key, p.site
            )
            require(profile.public() == public, "profile changed")
            chosen[row["arm"]] = profile
        tasks = read_inputs(root / "inputs.jsonl")
        config = RunConfig(**plan["config"])
        journal = RequestJournal(
            root / "journal.sqlite3", {"plan_sha256": digest(root / "plan.json")}
        )
        state = {
            "status": "running",
            "reason": None,
            "plan_sha256": digest(root / "plan.json"),
            "completed": [],
        }
        atomic_json(root / "collection.json", state)
        start = time.monotonic()
        try:
            for row in plan["candidates"]:
                budget = ServiceBudget(config, journal, row["arm"])
                budget.started = (
                    start  # One batch wall deadline across all candidate arms.
                )
                for task in tasks:
                    validate(root, current=True)
                    if time.monotonic() - start >= config.max_seconds:
                        state.update(status="stopped", reason="BATCH_DEADLINE")
                        break
                    budget.case(task.case_id)
                    stage = {"kind": "fulltext", "prompt_sha256": plan["prompt_sha256"]}
                    budget.start_stage(stage)
                    phases = []
                    target = (
                        root
                        / "wire"
                        / fingerprint([row["arm"], task.case_id, fingerprint(stage), 0])
                    )

                    def observe(event, phases=phases, target=target):
                        phases.append(event)
                        atomic_json(target.with_suffix(".json"), phases)

                    profile = chosen[row["arm"]]
                    print(
                        json.dumps(
                            {
                                "arm": row["arm"],
                                "model": profile.model,
                                "case_id": task.case_id,
                                "phase": "start",
                            }
                        ),
                        flush=True,
                    )
                    client = SafeProvider(
                        factory(profile, observer=observe),
                        [p.api_key for p in profiles.values()],
                    )
                    event = execute_task(
                        task, JournalProvider(client, budget), config, budget
                    )
                    journal.save_event(row["arm"], task.case_id, event)
                    state["completed"].append([row["arm"], task.case_id])
                    if event["decision"]["reason"] in EXTRA_STOPS:
                        budget.abort(event["decision"]["reason"])
                    if budget.abort_code:
                        state.update(status="stopped", reason=budget.abort_code)
                    atomic_json(root / "collection.json", state)
                    print(
                        json.dumps(
                            {
                                "arm": row["arm"],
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
                elapsed_seconds=time.monotonic() - start,
            )
            atomic_json(root / "collection.json", state)
            journal.close()
    return state


def audit(root, output):
    require(not output.exists(), "choose a fresh audit directory")
    with writer_lock(root / "writer.lock"):
        plan = validate(root)
        state = read(root / "collection.json")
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
                "journal identity differs",
            )
            requests = [
                dict(r)
                for r in db.execute("SELECT * FROM requests ORDER BY sent_at,rowid")
            ]
            cases = [dict(r) for r in db.execute("SELECT * FROM cases ORDER BY rowid")]
        for request in requests:
            request["payload"] = (
                json.loads(request["receipt"]) if request["receipt"] else None
            )
            if request["state"] == "done":
                require(
                    fingerprint(request["payload"]) == request["receipt_hash"],
                    "request receipt changed",
                )
        totals = accounting(requests)
        require(
            totals == state["accounting"]
            and totals["unknown_inflight"] == 0
            and all(r["state"] == "done" for r in requests),
            "incomplete or different request accounting",
        )
        tasks = read_inputs(root / "inputs.jsonl")
        by_id = {t.case_id: t for t in tasks}
        schedule = [
            [row["arm"], t.case_id] for row in plan["candidates"] for t in tasks
        ]
        require(
            state["completed"]
            == [[c["arm"], c["case_id"]] for c in cases]
            == schedule[: len(cases)],
            "case order differs",
        )
        require(
            state["status"] != "finished" or len(cases) == len(schedule),
            "finished before whole cohort",
        )
        config = RunConfig(**plan["config"])
        require(
            len(requests) <= config.max_calls
            and all(
                b["sent_at"] - a["sent_at"] >= config.min_request_interval - 0.1
                for a, b in pairwise(requests)
            ),
            "request budget or spacing differs",
        )
        predictions = {row["arm"]: [] for row in plan["candidates"]}
        stats, payloads = [], []
        for index, case in enumerate(cases):
            event = json.loads(case["event"])
            require(fingerprint(event) == case["event_hash"], "terminal event changed")
            task = by_id[case["case_id"]]
            matching = [
                r
                for r in requests
                if (r["arm"], r["case_id"]) == (case["arm"], case["case_id"])
            ]
            require(
                len(matching) == len(event["attempts"]) <= 1,
                "case request count differs",
            )
            receipt = matching[0]["payload"] if matching else None
            if matching:
                row = matching[0]
                stage = fingerprint(
                    {"kind": "fulltext", "prompt_sha256": plan["prompt_sha256"]}
                )
                require(
                    row["stage"] == stage
                    and row["position"] == 0
                    and row["request_hash"]
                    == fingerprint(
                        {
                            "messages": messages(task),
                            "max_output_tokens": config.max_output_tokens,
                        }
                    ),
                    "submitted prompt differs",
                )
                require(
                    row["tokens"]
                    == len(json.dumps(messages(task), ensure_ascii=False).encode())
                    + 512
                    + config.max_output_tokens
                    and 0 < row["timeout"] <= config.request_timeout,
                    "request reservation differs",
                )
                phases = read(
                    (
                        root
                        / "wire"
                        / fingerprint([row["arm"], row["case_id"], stage, 0])
                    ).with_suffix(".json")
                )
                require(
                    phases[0]["event"] == "request_started"
                    and (
                        phases[-1]["event"] == "decoded"
                        if receipt["kind"] == "completion"
                        else phases[-1]["error_code"] == receipt["code"]
                    ),
                    "transport trace differs",
                )
                payloads.append(receipt)

            class Replay:
                def complete(
                    self,
                    prompt,
                    *,
                    timeout,
                    max_output_tokens,
                    task=task,
                    receipt=receipt,
                ):
                    require(
                        prompt == messages(task)
                        and max_output_tokens == config.max_output_tokens
                        and receipt is not None,
                        "replay request differs",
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
            if receipt is None and event["decision"]["reason"] == "RUN_DEADLINE":
                require(
                    state["elapsed_seconds"] >= config.max_seconds - 0.1,
                    "unproven deadline",
                )
                replay_budget.reserve = lambda tokens: (False, "RUN_DEADLINE")
            replay = execute_task(task, Replay(), replay_config, replay_budget)
            require(
                replay["decision"] == event["decision"]
                and replay["input_token_estimate"] == event["input_token_estimate"],
                "raw decision replay differs",
            )
            if receipt is not None and receipt["kind"] == "completion":
                require(
                    all(
                        event["attempts"][0].get(k) == receipt["completion"][field]
                        for k, field in (
                            ("content", "content"),
                            ("usage", "usage"),
                            ("response_model", "model"),
                            ("response_id", "response_id"),
                            ("finish_reason", "finish_reason"),
                        )
                    ),
                    "attempt content differs",
                )
            elif receipt is not None:
                require(
                    event["attempts"][0]["error_code"] == receipt["code"]
                    and "content" not in event["attempts"][0],
                    "error attempt differs",
                )
            code = receipt["code"] if receipt and receipt["kind"] == "error" else None
            stop = (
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
                if circuit_trigger(payloads)
                else None
            )
            require(
                not stop or index == len(cases) - 1 and state["reason"] == stop,
                "continued after service stop",
            )
            predictions[case["arm"]].append(event["decision"])
            stats.append(
                {
                    "arm": case["arm"],
                    "case_id": task.case_id,
                    "request_prompt_contains_full_text": receipt is not None,
                    "decision": event["decision"],
                    "usage": receipt.get("completion", {}).get("usage")
                    if receipt
                    else None,
                }
            )
        require(
            len(list((root / "wire").glob("*.json"))) == len(requests),
            "unlinked transport trace",
        )
        require(
            state["reason"] is None
            if state["status"] == "finished"
            else bool(state["reason"]),
            "stop status differs",
        )
        # Gold is evaluator-owned and first opened only after all saved events replay.
        from app.verification.models import GoldLabel
        from eval.contract_nli.score import read_jsonl
        from eval.contract_nli.scoring import score_predictions

        dataset = Path(plan["dataset"])
        require(digest(dataset / "gold.jsonl") == plan["gold_sha256"], "gold changed")
        gold = [
            GoldLabel.model_validate(row)
            for row in read_jsonl(dataset / "gold.jsonl")
            if row["case_id"] in by_id
        ]
        require(all(g.split == "dev" for g in gold), "gold split differs")
        results = []
        output.mkdir(parents=True)
        for candidate in plan["candidates"]:
            arm = candidate["arm"]
            score = score_predictions(tasks, gold, predictions[arm])
            subset = [r for r in requests if r["arm"] == arm]
            result = {
                **candidate,
                "case_count": len(tasks),
                "collected_cases": len(predictions[arm]),
                "label_correct": sum(c["label_correct"] for c in score["cases"]),
                "joint_exact_correct": sum(c["joint_exact"] for c in score["cases"]),
                "metrics": score["metrics"],
                "accounting": accounting(subset),
                "protocol_ready": score["metrics"]["completed"] == len(tasks),
            }
            results.append(result)
            atomic_json(output / f"{arm}-score.json", score)
        summary = {
            "schema_version": VERSION + "/audit",
            "plan_sha256": digest(root / "plan.json"),
            "status": state["status"],
            "reason": state["reason"],
            "accounting": totals,
            "metadata_requests": read(root / "catalog-collection.json")[
                "recorded_sites"
            ],
            "results": results,
            "excluded": plan["excluded"],
            "role_effect_evaluation_available": False,
            "amount": None,
            "api_calls_in_audit": 0,
            "limitations": plan["limitations"],
        }
        atomic_json(output / "requests.json", stats)
        atomic_json(output / "summary.json", summary)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("catalog", "prepare", "execute", "audit"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--audit-output", type=Path)
    parser.add_argument("--env-file", type=Path, default=Path(".env"))
    parser.add_argument(
        "--dataset",
        type=Path,
        default=Path("data/external/contract_nli/prepared-v1/dev"),
    )
    args = parser.parse_args()
    if args.phase == "audit":
        require(args.audit_output is not None, "audit output required")
        result = audit(args.output, args.audit_output)
    else:
        profiles = configured(args.env_file)
        result = {
            "catalog": lambda: catalog(args.output, profiles),
            "prepare": lambda: prepare(args.output, args.dataset, profiles),
            "execute": lambda: execute(args.output, profiles),
        }[args.phase]()
        if args.phase == "prepare":
            result = {
                "prepared_candidates": len(result["candidates"]),
                "case_count": 6,
                "max_calls": result["config"]["max_calls"],
                "api_calls": 0,
            }
    print(json.dumps(result, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
