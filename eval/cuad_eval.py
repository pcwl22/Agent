"""CUAD-format evaluation entrypoint.

This intentionally reads CUAD's original SQuAD-style JSON and reports coverage
against the current deterministic rule engine where category mappings exist.

Usage:
  python -m eval.cuad_eval path/to/CUAD.json
"""
from __future__ import annotations

import argparse
import logging
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.cuad import dataset_stats, iter_examples, load_cuad, mapped_rule_ids  # noqa: E402
from app.parser import split_clauses  # noqa: E402
from app.rule_engine import RuleEngine  # noqa: E402

_ROOT = Path(__file__).resolve().parent.parent
_RULES_PATH = _ROOT / "rules" / "general_commercial"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Evaluate native CUAD JSON coverage.")
    parser.add_argument("path", help="Path to CUAD SQuAD-style JSON")
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Show parser and rule engine INFO logs while evaluating",
    )
    args = parser.parse_args(argv)
    if not args.verbose:
        logging.getLogger("app.parser").setLevel(logging.WARNING)
        logging.getLogger("app.rule_engine").setLevel(logging.WARNING)

    dataset = load_cuad(args.path)
    examples = iter_examples(dataset)
    stats = dataset_stats(dataset)
    engine = RuleEngine(_RULES_PATH)

    category_counts: Counter[str] = Counter(e.category for e in examples)
    mapped_counts: Counter[str] = Counter()
    covered_counts: Counter[str] = Counter()
    positive_covered_counts: Counter[str] = Counter()
    unmapped: set[str] = set()

    contexts: dict[str, str] = {}
    for example in examples:
        contexts.setdefault(example.title, example.context)

    hits_by_title: dict[str, set[str]] = {}
    for title, context in contexts.items():
        findings = engine.run(context, split_clauses(context), contract_type="cuad")
        hits_by_title[title] = {
            finding.evidence.rule_id
            for finding in findings
            if finding.evidence.rule_id
        }

    by_category_titles: dict[str, set[str]] = defaultdict(set)
    by_category_positive_titles: dict[str, set[str]] = defaultdict(set)
    for example in examples:
        by_category_titles[example.category].add(example.title)
        if example.answers:
            by_category_positive_titles[example.category].add(example.title)

    for category, titles in by_category_titles.items():
        rule_ids = mapped_rule_ids(category)
        if not rule_ids:
            unmapped.add(category)
            continue
        mapped_counts[category] = category_counts[category]
        for title in titles:
            if hits_by_title.get(title, set()) & rule_ids:
                covered_counts[category] += 1
        for title in by_category_positive_titles[category]:
            if hits_by_title.get(title, set()) & rule_ids:
                positive_covered_counts[category] += 1

    print("=" * 72)
    print("CUAD dataset integration check")
    print("=" * 72)
    print(
        f"documents={stats['documents']} paragraphs={stats['paragraphs']} "
        f"qas={stats['qas']} answers={stats['answers']}"
    )
    print(f"categories={len(category_counts)} mapped={len(mapped_counts)} unmapped={len(unmapped)}")
    print("\nTop categories:")
    for category, count in category_counts.most_common(12):
        mapped = "mapped" if mapped_rule_ids(category) else "unmapped"
        print(f"  {category:36s} {count:5d}  {mapped}")

    print("\nMapped category coverage by contract title:")
    for category in sorted(mapped_counts):
        total_titles = len(by_category_titles[category])
        covered = covered_counts[category]
        print(f"  {category:36s} {covered:4d}/{total_titles:<4d}")

    print("\nAnswer-positive coverage by contract title:")
    for category in sorted(mapped_counts):
        positive_titles = len(by_category_positive_titles[category])
        if positive_titles == 0:
            continue
        covered = positive_covered_counts[category]
        ratio = covered / positive_titles
        print(f"  {category:36s} {covered:4d}/{positive_titles:<4d} {ratio:6.1%}")

    if unmapped:
        print("\nUnmapped categories need rule/label mapping:")
        for category in sorted(unmapped)[:30]:
            print(f"  - {category}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
