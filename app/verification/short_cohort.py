"""Fixed input-order length-only development cohort; never imports/opens gold."""

import json

from app.verification.baseline import digest, read_inputs, unique_json

VERSION = "input-order-dev-le6000-three-documents-two-hypotheses/v1"
RULES = {
    "max_document_characters": 6000,
    "documents": 3,
    "hypotheses_per_document": 2,
    "order": "Original prepared input order; first qualifying documents, first hypotheses per document.",
    "uses_gold_or_model_success": False,
}
BUDGETS = {
    "request_seconds": 120,
    "case_seconds": 150,
    "batch_seconds": 1200,
    "max_output_tokens": 8192,
    "concurrency": 1,
    "min_request_interval": 10,
    "max_attempts": 1,
    "max_inference_calls": 7,
}


def select(dataset):
    grouped = {}
    for task in read_inputs(dataset / "inputs.jsonl"):
        group = grouped.setdefault(task.document_id, [])
        if group and (task.text, task.document_sha256, task.spans) != (
            group[0].text,
            group[0].document_sha256,
            group[0].spans,
        ):
            raise ValueError("same document has inconsistent source")
        group.append(task)
    eligible = [g for g in grouped.values() if len(g[0].text) <= 6000]
    if len(eligible) < 3 or any(len(g) < 2 for g in eligible[:3]):
        raise ValueError("length cohort needs first3 documents with two hypotheses")
    return [t for g in eligible[:3] for t in g[:2]], {
        "input_documents": len(grouped),
        "eligible_documents": len(eligible),
    }


def descriptors(tasks):
    return [
        {
            "case_id": t.case_id,
            "document_id": t.document_id,
            "document_characters": len(t.text),
            "document_sha256": t.document_sha256,
            "original_span_ids": len(t.spans),
        }
        for t in tasks
    ]


def validate_record(path, dataset, *, model, protocol):
    record = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_json)
    tasks, inventory = select(dataset)
    if not (
        record["status"] == "proposed_not_executed"
        and record["api_calls"] == 0
        and record["gold_opened"] is False
        and record["dataset"] == str(dataset.resolve())
        and record["dataset_inputs_sha256"] == digest(dataset / "inputs.jsonl")
        and record["selection"] == RULES
        and record["inventory"] == inventory
        and record["cases"] == descriptors(tasks)
        and record["proposed_model"] == model
        and record["proposed_protocol"] == protocol
        and record["proposed_budgets"] == BUDGETS
    ):
        raise ValueError("short cohort record differs from fixed policy")
    return tasks
