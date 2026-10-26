"""Original, targeted scope regression fixtures; NOT official/held-out ContractNLI.

Gold and family metadata are exported separately from inference inputs. Fixtures are
authored after observing development errors; they test mechanisms, not generalization.
"""

import argparse
import hashlib
from collections import Counter
from pathlib import Path

from app.verification.baseline import digest
from app.verification.models import EvidenceSpan, GoldLabel, VerificationInput
from eval.contract_nli.prepare import write_json

# One author, no independent legal annotation. Each triple changes the operative text
# while keeping the exact hypothesis. E/C cases include controls against N-only bias.
FAMILIES = (
    (
        "license_vs_access",
        "This agreement grants the Recipient an intellectual-property license to the Confidential Information.",
        (
            (
                "NotMentioned",
                (
                    "The Recipient may inspect the Confidential Information solely to assess the proposed project.",
                ),
            ),
            (
                "Entailment",
                (
                    "This agreement grants the Recipient an intellectual-property license to the Confidential Information for the project.",
                ),
            ),
            (
                "Contradiction",
                (
                    "No intellectual-property license to any Confidential Information is granted to the Recipient under this agreement.",
                ),
            ),
        ),
    ),
    (
        "copy_exception_and_actor",
        "The Recipient may make a copy of some Confidential Information in some circumstances.",
        (
            (
                "Contradiction",
                (
                    "The Recipient is prohibited from making any copy of any Confidential Information under all circumstances, without exception.",
                ),
            ),
            (
                "NotMentioned",
                (
                    "The Discloser may make copies of its own Confidential Information for its internal archive.",
                ),
            ),
            (
                "Entailment",
                (
                    "The Recipient must not copy the Confidential Information, except as permitted in the following sentence.",
                    "With the Discloser's written consent, the Recipient is expressly permitted to make one encrypted copy of the Confidential Information.",
                ),
            ),
        ),
    ),
    (
        "retention_and_trigger",
        "The Recipient may retain some Confidential Information after completing the contractual return process.",
        (
            (
                "Entailment",
                (
                    "At the Discloser's request, the Recipient must return all Confidential Information, subject to the following exception.",
                    "The Recipient is expressly permitted to retain one archival copy of the Confidential Information after completing that return process.",
                ),
            ),
            (
                "Contradiction",
                (
                    "At the end of the return process, the Recipient must have returned every original and copy of the Confidential Information and must retain none thereafter, without exception.",
                ),
            ),
            (
                "NotMentioned",
                (
                    "The Recipient may retain the Confidential Information during the assessment period before any return request is made.",
                ),
            ),
        ),
    ),
    (
        "information_category_and_exception",
        "The Recipient may disclose some Confidential Information to its employees in some circumstances.",
        (
            (
                "NotMentioned",
                (
                    "The Recipient may distribute Public Materials to its employees; Public Materials are expressly excluded from Confidential Information.",
                ),
            ),
            (
                "Entailment",
                (
                    "The Recipient must not disclose Confidential Information to anyone except as provided in the next sentence.",
                    "The Recipient may disclose Confidential Information to its employees who need it for the project and are bound by confidentiality obligations.",
                ),
            ),
            (
                "Contradiction",
                (
                    "The Recipient shall never disclose any Confidential Information to any of its employees under any circumstances, without exception.",
                ),
            ),
        ),
    ),
)


def records():
    tasks, gold, annotations = [], [], []
    for family, hypothesis, variants in FAMILIES:
        for label, operative in variants:
            number = len(tasks) + 1
            sentences = (
                *operative,
                "Notices under this agreement shall be delivered by email.",
            )
            text = "\n".join(sentences)
            spans, cursor = [], 0
            for i, sentence in enumerate(sentences):
                spans.append(
                    EvidenceSpan(span_id=i, start=cursor, end=cursor + len(sentence))
                )
                cursor += len(sentence) + 1
            task = VerificationInput(
                case_id=f"synthetic-scope-v1:{number}",
                document_id=str(number),
                hypothesis_id="h1",
                hypothesis=hypothesis,
                text=text,
                spans=tuple(spans),
                source_url="urn:original-synthetic:scope-v1",
                document_sha256=hashlib.sha256(text.encode()).hexdigest(),
            )
            tasks.append(task)
            gold.append(
                GoldLabel(
                    case_id=task.case_id,
                    document_id=task.document_id,
                    hypothesis_id=task.hypothesis_id,
                    split="dev",
                    label=label,
                    evidence_span_ids=()
                    if label == "NotMentioned"
                    else tuple(range(len(operative))),
                )
            )
            annotations.append({"case_id": task.case_id, "family": family})
    return tasks, gold, annotations


def prepare(output):
    if output.exists():
        raise ValueError("choose a new synthetic output directory")
    tasks, gold, annotations = records()
    output.mkdir(parents=True)
    for filename, values in (("inputs.jsonl", tasks), ("gold.jsonl", gold)):
        (output / filename).write_text(
            "".join(v.model_dump_json() + "\n" for v in values), encoding="utf-8"
        )
    write_json(output / "annotations.json", annotations)
    manifest = {
        "schema_version": "targeted-synthetic-scope/v1",
        "split": "dev",
        "origin": "Original synthetic fixtures authored after development error analysis; not sampled from official ContractNLI.",
        "limitations": "One author; not independently annotated, held out, or representative. Counterfactual family cases are dependent. Tests scope handling, not legal advice or efficacy.",
        "cases": len(tasks),
        "documents": len(tasks),
        "families": len(FAMILIES),
        "label_counts": dict(Counter(g.label for g in gold)),
        "generator_sha256": digest(Path(__file__)),
        **{
            f"{name}_sha256": digest(output / f"{name}.jsonl")
            for name in ("inputs", "gold")
        },
        "annotations_sha256": digest(output / "annotations.json"),
    }
    write_json(output / "manifest.json", manifest)
    return manifest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    prepare(parser.parse_args().output)
