"""New original citation/selection development fixtures, not a held-out benchmark."""

import argparse
import hashlib
from collections import Counter
from pathlib import Path

from app.verification.baseline import digest
from app.verification.models import EvidenceSpan, GoldLabel, VerificationInput
from eval.contract_nli.prepare import write_json

AUDIT = "The Recipient may give Confidential Information to its external accountants for the annual audit."
ARCHIVE = "The Recipient may keep an encrypted copy of Confidential Information after this agreement expires."
CASES = (
    (
        "audit_recipient",
        AUDIT,
        "Entailment",
        (
            "The Recipient must not give Confidential Information to any outside person except as permitted by the next clause.",
            "For the annual audit, the Recipient may give Confidential Information to its external accountants who have signed confidentiality undertakings.",
        ),
        (3, 4),
    ),
    (
        "audit_recipient",
        AUDIT,
        "Contradiction",
        (
            "The Recipient is prohibited from giving any Confidential Information to its external accountants, including for an annual audit, without exception.",
            "The parties will meet each September to discuss delivery schedules.",
        ),
        (3,),
    ),
    (
        "audit_recipient",
        AUDIT,
        "NotMentioned",
        (
            "The Recipient may give Public Statements to its external accountants for the annual audit.",
            "Public Statements are not Confidential Information.",
        ),
        (),
    ),
    (
        "archive_trigger",
        ARCHIVE,
        "NotMentioned",
        (
            "During testing before this agreement expires, the Recipient may keep an encrypted copy of Confidential Information.",
            "The parties will meet each September to discuss delivery schedules.",
        ),
        (),
    ),
    (
        "archive_trigger",
        ARCHIVE,
        "Entailment",
        (
            "After this agreement expires, the Recipient may keep one encrypted copy of Confidential Information solely for its regulatory archive.",
            "The parties will meet each September to discuss delivery schedules.",
        ),
        (3,),
    ),
    (
        "archive_trigger",
        ARCHIVE,
        "Contradiction",
        (
            "When this agreement expires, the Recipient must return every copy of Confidential Information; keeping any copy, including an encrypted copy, is prohibited thereafter without exception.",
            "The parties will meet each September to discuss delivery schedules.",
        ),
        (3,),
    ),
)


def prepare(output):
    if output.exists():
        raise ValueError("choose a new fixture directory")
    tasks, gold, annotations = [], [], []
    for index, (family, hypothesis, label, clauses, ids) in enumerate(CASES, 1):
        sentences = (
            "The Recipient receives Technical Records from the Owner.",
            "Confidential Information means Technical Records marked Restricted.",
            "Notices must be sent to the address specified on the signature page.",
            *clauses,
        )
        text = "\n".join(sentences)
        spans, cursor = [], 0
        for span_id, sentence in enumerate(sentences):
            spans.append(
                EvidenceSpan(span_id=span_id, start=cursor, end=cursor + len(sentence))
            )
            cursor += len(sentence) + 1
        task = VerificationInput(
            case_id=f"synthetic-binding-v1:{index}",
            document_id=str(200 + index),
            hypothesis_id="h1",
            hypothesis=hypothesis,
            text=text,
            spans=tuple(spans),
            source_url="urn:original-synthetic:binding-v1",
            document_sha256=hashlib.sha256(text.encode()).hexdigest(),
        )
        tasks.append(task)
        gold.append(
            GoldLabel(
                case_id=task.case_id,
                document_id=task.document_id,
                hypothesis_id="h1",
                split="dev",
                label=label,
                evidence_span_ids=ids,
            )
        )
        annotations.append({"case_id": task.case_id, "family": family})
    output.mkdir(parents=True)
    for filename, values in (("inputs.jsonl", tasks), ("gold.jsonl", gold)):
        (output / filename).write_text(
            "".join(v.model_dump_json() + "\n" for v in values), encoding="utf-8"
        )
    write_json(output / "annotations.json", annotations)
    manifest = {
        "schema_version": "synthetic-binding/v1",
        "split": "dev",
        "origin": "Six new original synthetic development cases; not official ContractNLI.",
        "limitations": "Authored after prior error analysis by one author; not independently annotated or held out. Cases within each family are dependent.",
        "cases": len(tasks),
        "documents": len(tasks),
        "label_counts": dict(Counter(g.label for g in gold)),
        "generator_sha256": digest(Path(__file__)),
        "inputs_sha256": digest(output / "inputs.jsonl"),
        "gold_sha256": digest(output / "gold.jsonl"),
        "annotations_sha256": digest(output / "annotations.json"),
    }
    write_json(output / "manifest.json", manifest)
    return manifest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    prepare(parser.parse_args().output)
