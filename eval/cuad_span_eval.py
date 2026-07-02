"""Sample CUAD span extraction with the configured chat model.

Usage:
  python -m eval.cuad_span_eval data/external/cuad/CUADv1.json --category "Price Restrictions" --limit 3
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.cuad import iter_examples, load_cuad  # noqa: E402
from app.cuad_span_extractor import CUADSpanExtractor  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run model-based CUAD span extraction.")
    parser.add_argument("path", help="Path to CUAD SQuAD-style JSON")
    parser.add_argument("--category", required=True, help="CUAD category to sample")
    parser.add_argument("--limit", type=int, default=3, help="Number of positive examples to run")
    parser.add_argument(
        "--max-context-chars",
        type=int,
        default=24000,
        help="Maximum context characters sent to the model per example",
    )
    args = parser.parse_args(argv)

    dataset = load_cuad(args.path)
    examples = [
        example
        for example in iter_examples(dataset)
        if example.category == args.category and example.answers
    ][: args.limit]

    extractor = CUADSpanExtractor()
    results = []
    for example in examples:
        extraction = extractor.extract(
            context=example.context,
            category=example.category,
            question=example.question,
            max_context_chars=args.max_context_chars,
        )
        gold = [
            {"text": answer.text, "answer_start": answer.answer_start}
            for answer in example.answers
        ]
        results.append(
            {
                "title": example.title,
                "category": example.category,
                "qa_id": example.qa_id,
                "gold": gold,
                "prediction": extraction.model_dump(),
            }
        )

    print(json.dumps({"count": len(results), "results": results}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
