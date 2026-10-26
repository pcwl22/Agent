"""Evaluator-only evidence coverage and omission decomposition; never feeds gold back."""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path

from app.verification.agent import AgentConfig, execution_profile, fixed_retrieval
from app.verification.baseline import digest, read_inputs, snapshot_code
from app.verification.models import GoldLabel, VerificationDecision
from app.verification.source_view import validate_view
from app.verification.tools import DocumentTools, ToolResult
from eval.contract_nli.prepare import write_json
from eval.contract_nli.score import read_jsonl
from eval.contract_nli.scoring import score_predictions


def source_inputs(dataset):
    manifest = json.loads((dataset / "manifest.json").read_text(encoding="utf-8"))
    if manifest["split"] not in {"train", "dev"}:
        raise ValueError("this development audit does not accept test labels")
    if digest(dataset / "inputs.jsonl") != manifest["inputs_sha256"]:
        raise ValueError("dataset input hash mismatch")
    tasks = read_inputs(dataset / "inputs.jsonl")
    if digest(dataset / "inputs.jsonl") != manifest["inputs_sha256"]:
        raise ValueError("dataset input changed while reading")
    return manifest, tasks


def load_gold(dataset, manifest, tasks):
    if digest(dataset / "gold.jsonl") != manifest["gold_sha256"]:
        raise ValueError("dataset gold hash mismatch")
    gold = [GoldLabel.model_validate(r) for r in read_jsonl(dataset / "gold.jsonl")]
    if any(g.split != manifest["split"] for g in gold):
        raise ValueError("gold split mismatch")
    # Reuse strict cohort/identity/known-span validation, without producing predictions.
    score_predictions(tasks, gold, [])
    return {g.case_id: g for g in gold}


def coverage(task, raw_results):
    """Count whole original spans covered by exact returned source intervals."""
    ranges = []
    spans = {s.span_id: s for s in task.spans}
    for raw in raw_results:
        result = ToolResult.model_validate(raw)
        if (result.document_id, result.document_sha256) != (
            task.document_id,
            task.document_sha256,
        ):
            raise ValueError("tool source identity mismatch")
        if result.status != "ok" and (result.passages or result.references):
            raise ValueError("failed tool returned source")
        for passage in result.passages:
            if (
                not 0 <= passage.start < passage.end <= len(task.text)
                or passage.text != task.text[passage.start : passage.end]
            ):
                raise ValueError("tool passage differs from original source")
            if passage.span_id is not None:
                span = spans.get(passage.span_id)
                if span is None or (span.start, span.end) != (
                    passage.start,
                    passage.end,
                ):
                    raise ValueError("tool passage span identity mismatch")
            ranges.append((passage.start, passage.end))
    merged = []
    for start, end in sorted(ranges):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    visible = {
        s.span_id
        for s in task.spans
        if any(a <= s.start and s.end <= b for a, b in merged)
    }
    return visible, sum(b - a for a, b in merged)


def trace_coverage(task, event, strategy, *, require_citation_view=False):
    if strategy == "full-contract-single-model":
        # This prompt always contains full text; no calls means nothing was submitted.
        visible = {s.span_id for s in task.spans} if event["attempts"] else set()
        return visible, visible, len(task.text) if visible else 0, 0, 0
    calls = event.get("tool_calls", [])
    results = [c["result"] for c in calls]
    audits = event.get("tool_events", [])
    if len(audits) != len(results):
        raise ValueError("tool audit count differs")
    for raw, audit in zip(results, audits, strict=True):
        result = ToolResult.model_validate(raw)
        if (
            hashlib.sha256(result.model_dump_json().encode()).hexdigest()
            != audit["result_sha256"]
        ):
            raise ValueError("tool result audit hash mismatch")
    returned, _ = coverage(task, results)
    sent_results = []
    if event["attempts"]:
        target = event["attempts"][-1]["messages_sha256"]
        history = event["transcript"]
        prefix = None
        for end in range(1, len(history) + 1):
            candidate = history[:end]
            if (
                hashlib.sha256(
                    json.dumps(candidate, ensure_ascii=False).encode()
                ).hexdigest()
                == target
            ):
                prefix = candidate
                break
        if prefix is None:
            raise ValueError("last submitted prompt hash cannot be reconstructed")
        for message in prefix:
            if message["role"] != "user":
                continue
            payload = json.loads(message["content"])
            if "tool_result" in payload:
                if require_citation_view and "citation_view" not in payload:
                    raise ValueError("required citation view is missing")
                validate_view(task, payload)
                sent_results.append(payload["tool_result"])
        if sent_results != results[: len(sent_results)]:
            raise ValueError("submitted tool results differ from audit trail")
    submitted, characters = coverage(task, sent_results)
    return returned, submitted, characters, len(calls), len(calls) - len(sent_results)


def case_diagnostic(
    task,
    gold,
    returned,
    submitted,
    characters,
    *,
    decision=None,
    tool_calls=0,
    unsubmitted=0,
):
    expected = set(gold.evidence_span_ids)
    predicted = set(decision.evidence_span_ids) if decision else set()
    if not submitted <= returned:
        raise ValueError("submitted source exceeds returned source")
    return {
        "case_id": task.case_id,
        "document_id": task.document_id,
        "hypothesis_id": task.hypothesis_id,
        "gold_label": gold.label,
        "status": decision.status if decision else "retrieval_only",
        "reason": decision.reason
        if decision and decision.status != "completed"
        else None,
        "label_correct": decision.label == gold.label if decision else None,
        "gold_span_ids": sorted(expected),
        "returned_span_ids": sorted(returned),
        "submitted_span_ids": sorted(submitted),
        "predicted_span_ids": sorted(predicted),
        "gold_not_retrieved": sorted(expected - returned),
        "gold_retrieved_not_submitted": sorted((expected & returned) - submitted),
        "gold_submitted_not_cited": sorted((expected & submitted) - predicted)
        if decision
        else None,
        "extra_citations": sorted(predicted - expected) if decision else None,
        "all_gold_submitted": expected <= submitted if expected else None,
        "submitted_characters": characters,
        "source_character_fraction": characters / len(task.text),
        "tool_calls": tool_calls,
        "unsubmitted_tool_calls": unsubmitted,
    }


def summarize(rows):
    eligible = [r for r in rows if r["gold_span_ids"]]
    denominator = sum(len(r["gold_span_ids"]) for r in eligible)
    returned = sum(
        len(set(r["gold_span_ids"]) & set(r["returned_span_ids"])) for r in eligible
    )
    submitted = sum(
        len(set(r["gold_span_ids"]) & set(r["submitted_span_ids"])) for r in eligible
    )
    by_document = {}
    for row in eligible:
        counts = by_document.setdefault(row["document_id"], [0, 0])
        counts[0] += len(set(row["gold_span_ids"]) & set(row["submitted_span_ids"]))
        counts[1] += len(row["gold_span_ids"])
    decisions = [r for r in rows if r["status"] != "retrieval_only"]
    return {
        "cases": len(rows),
        "documents": len({r["document_id"] for r in rows}),
        "evidence_eligible_cases": len(eligible),
        "gold_spans": denominator,
        "returned_gold_spans": returned,
        "submitted_gold_spans": submitted,
        "returned_span_micro_recall": returned / denominator if denominator else None,
        "submitted_span_micro_recall": submitted / denominator if denominator else None,
        "all_gold_submitted_cases": sum(r["all_gold_submitted"] for r in eligible),
        "all_gold_submitted_rate": sum(r["all_gold_submitted"] for r in eligible)
        / len(eligible)
        if eligible
        else None,
        "document_macro_submitted_recall": sum(a / b for a, b in by_document.values())
        / len(by_document)
        if by_document
        else None,
        "mean_source_character_fraction": sum(
            r["source_character_fraction"] for r in rows
        )
        / len(rows),
        "gold_not_retrieved": sum(len(r["gold_not_retrieved"]) for r in rows),
        "gold_retrieved_not_submitted": sum(
            len(r["gold_retrieved_not_submitted"]) for r in rows
        ),
        "gold_submitted_not_cited": sum(
            len(r["gold_submitted_not_cited"]) for r in decisions
        )
        if decisions
        else None,
        "extra_citations": sum(len(r["extra_citations"]) for r in decisions)
        if decisions
        else None,
        "completed_label_errors_with_all_gold_submitted": sum(
            r["status"] == "completed"
            and not r["label_correct"]
            and r["all_gold_submitted"] is True
            for r in decisions
        ),
        "status_counts": dict(Counter(r["status"] for r in rows)),
        "tool_calls": sum(r["tool_calls"] for r in rows),
        "unsubmitted_tool_calls": sum(r["unsubmitted_tool_calls"] for r in rows),
    }


def audit(dataset: Path, output: Path, *, run_dir: Path | None = None):
    if output.exists():
        raise ValueError("audit output exists; choose a new ID")
    source, tasks = source_inputs(dataset)
    provenance = {
        "dataset_manifest_sha256": digest(dataset / "manifest.json"),
        "audit_source_sha256": digest(Path(__file__)),
    }
    if run_dir is None:
        settings = AgentConfig()
        # No gold is read until retrieval has completed for all cases.
        results = {}
        for task in tasks:
            session = DocumentTools(task, settings.tools)
            raw = []

            def call(request, session=session, raw=raw):
                result = session.execute(request)
                raw.append(result.model_dump(mode="json"))
                if result.status == "budget_exceeded":
                    raise RetrievalStopped(result.error)
                return result

            stop = None
            try:
                fixed_retrieval(task, call)
            except RetrievalStopped as exc:
                stop = str(exc)
            seen, chars = coverage(task, raw)
            results[task.case_id] = (
                seen,
                set() if stop else seen,
                0 if stop else chars,
                None,
                len(raw),
                len(raw) if stop else 0,
                stop,
            )
        provenance.update(
            mode="fixed-retrieval-offline",
            profile=execution_profile("fixed", settings),
            model_calls=0,
        )
    else:
        manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
        if (
            manifest["status"] != "finished"
            or manifest["source_inputs_sha256"] != source["inputs_sha256"]
        ):
            raise ValueError("unfinished run or different source split")
        for name, key in (
            ("inputs.jsonl", "selected_inputs_sha256"),
            ("events.jsonl", "events_sha256"),
            ("predictions.jsonl", "predictions_sha256"),
        ):
            if digest(run_dir / name) != manifest[key]:
                raise ValueError("run artifact hash mismatch")
        chosen = read_inputs(run_dir / "inputs.jsonl")
        original = {t.case_id: t for t in tasks}
        if any(original.get(t.case_id) != t for t in chosen):
            raise ValueError("selected inputs differ")
        events = read_jsonl(run_dir / "events.jsonl")
        predictions = read_jsonl(run_dir / "predictions.jsonl")
        if len(events) != len(chosen) or {e["case_id"] for e in events} != {
            t.case_id for t in chosen
        }:
            raise ValueError("event cohort mismatch")
        prediction_map = {p["case_id"]: p for p in predictions}
        if len(prediction_map) != len(predictions) or prediction_map.keys() != {
            t.case_id for t in chosen
        }:
            raise ValueError("prediction cohort mismatch")
        results = {}
        for event in events:
            task = original[event["case_id"]]
            if event["decision"] != prediction_map[task.case_id]:
                raise ValueError("event decision differs")
            decision = VerificationDecision.model_validate(event["decision"])
            decision.check_input(task)
            returned, submitted, chars, calls, unsubmitted = trace_coverage(
                task, event, manifest["baseline"]
            )
            results[task.case_id] = (
                returned,
                submitted,
                chars,
                decision,
                calls,
                unsubmitted,
                None,
            )
        provenance.update(
            mode="actual-run",
            run_manifest_sha256=digest(run_dir / "manifest.json"),
            strategy=manifest["baseline"],
        )
    gold = load_gold(dataset, source, tasks)
    rows = []
    for task in tasks:
        if task.case_id not in results:
            continue
        returned, submitted, chars, decision, calls, unsubmitted, stop = results[
            task.case_id
        ]
        row = case_diagnostic(
            task,
            gold[task.case_id],
            returned,
            submitted,
            chars,
            decision=decision,
            tool_calls=calls,
            unsubmitted=unsubmitted,
        )
        row["retrieval_stop"] = stop
        rows.append(row)
    report = {
        "schema_version": "evidence-retrieval-audit/v1",
        "provenance": provenance,
        "metrics": summarize(rows),
        "cases": rows,
        "by_hypothesis": {
            key: summarize([r for r in rows if r["hypothesis_id"] == key])
            for key in sorted({r["hypothesis_id"] for r in rows})
        },
        "note": "Full-span coverage from exact returned source; submitted means present in the last sent prompt, not proof the provider read it. NotMentioned excluded from gold-evidence recall. Omission categories are descriptive, not causal attribution. Offline results are potential context; actual runs may stop before submission.",
    }
    output.mkdir(parents=True)
    if run_dir is None:
        report["provenance"]["code"] = snapshot_code(output)
    write_json(output / "report.json", report)
    write_json(
        output / "summary.json", {k: v for k, v in report.items() if k != "cases"}
    )
    return report


class RetrievalStopped(Exception):
    pass


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--run", type=Path)
    args = parser.parse_args()
    report = audit(args.dataset, args.output, run_dir=args.run)
    print(json.dumps(report["metrics"], indent=2))


if __name__ == "__main__":
    main()
