"""Offline tool transcript on one input-only case; no model or gold is loaded."""

import argparse
import hashlib
import json
from pathlib import Path

from app.verification.baseline import read_inputs
from app.verification.tools import VERSION, DocumentTools


def demo(inputs: Path, output: Path, *, case_id: str | None = None) -> dict:
    if output.exists():
        raise ValueError("output exists; use a new directory")
    tasks = read_inputs(inputs)
    task = (
        tasks[0]
        if case_id is None
        else next((t for t in tasks if t.case_id == case_id), None)
    )
    if task is None:
        raise ValueError("case not found in inputs")
    session = DocumentTools(task)
    transcript = []

    def call(request):
        result = session.execute(request)
        transcript.append(
            {"request": request, "result": result.model_dump(mode="json")}
        )
        return result

    call({"operation": "read_document", "length": 1200})
    matches = call(
        {"operation": "search_clauses", "query": task.hypothesis[:300], "limit": 3}
    )
    call(
        {
            "operation": "find_definitions",
            "term": "Confidential Information",
            "limit": 3,
        }
    )
    valid_quote = forged_quote_rejected = None
    if matches.passages:
        passage = matches.passages[0]
        call({"operation": "read_neighbors", "span_id": passage.span_id})
        call({"operation": "find_references", "span_id": passage.span_id})
        quote = {
            "span_id": passage.span_id,
            "start": passage.start,
            "end": passage.end,
            "quote": passage.text,
        }
        result = call({"operation": "validate_evidence", "citations": [quote]})
        valid_quote = result.validations[0].valid
        result = call(
            {
                "operation": "validate_evidence",
                "citations": [{**quote, "quote": quote["quote"] + "!"}],
            }
        )
        forged_quote_rejected = not result.validations[0].valid
    manifest = {
        "version": VERSION,
        "case_id": task.case_id,
        "document_id": task.document_id,
        "document_sha256": task.document_sha256,
        "inputs_sha256": hashlib.sha256(inputs.read_bytes()).hexdigest(),
        "tool_source_sha256": hashlib.sha256(
            Path(__file__).with_name("tools.py").read_bytes()
        ).hexdigest(),
        "limits": session.limits.model_dump(),
        "calls": len(session.events),
        "valid_quote_accepted": valid_quote,
        "forged_quote_rejected": forged_quote_rejected,
        "model_calls": 0,
        "note": "Demonstrates tool contracts only. Retrieval quality and Agent reasoning are not evaluated.",
    }
    output.mkdir(parents=True)
    for name, data in [
        ("manifest.json", manifest),
        ("transcript.json", transcript),
        ("events.json", [event.model_dump() for event in session.events]),
        ("request_schema.json", session.request_schema()),
    ]:
        (output / name).write_text(
            json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--case-id")
    args = parser.parse_args()
    print(json.dumps(demo(args.inputs, args.output, case_id=args.case_id)))


if __name__ == "__main__":
    main()
