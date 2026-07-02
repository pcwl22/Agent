"""CUAD dataset adapter.

CUAD uses a SQuAD-style JSON format:

{
  "data": [
    {
      "title": "...",
      "paragraphs": [
        {
          "context": "contract text",
          "qas": [
            {
              "id": "...",
              "question": "...",
              "answers": [{"text": "...", "answer_start": 123}]
            }
          ]
        }
      ]
    }
  ]
}

This module preserves that format and exposes thin helpers for stats,
flattening, and mapping CUAD categories to this project's rule ids.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field


class CUADAnswer(BaseModel):
    text: str
    answer_start: int = 0


class CUADQuestion(BaseModel):
    id: str
    question: str
    answers: list[CUADAnswer] = Field(default_factory=list)
    is_impossible: bool = False


class CUADParagraph(BaseModel):
    context: str
    qas: list[CUADQuestion] = Field(default_factory=list)


class CUADDocument(BaseModel):
    title: str
    paragraphs: list[CUADParagraph] = Field(default_factory=list)


class CUADDataset(BaseModel):
    data: list[CUADDocument] = Field(default_factory=list)
    version: str | None = None


@dataclass(frozen=True)
class CUADExample:
    """Flattened CUAD QA item."""

    title: str
    context: str
    qa_id: str
    question: str
    category: str
    answers: tuple[CUADAnswer, ...]
    is_impossible: bool = False


CUAD_CATEGORY_TO_RULE_IDS: dict[str, set[str]] = {
    "Affiliate License Licensee": {"R-CUAD-AFFILIATE-LICENSE-LICENSEE"},
    "Affiliate License Licensor": {"R-CUAD-AFFILIATE-LICENSE-LICENSOR"},
    "Agreement Date": {"R-CUAD-AGREEMENT-DATE"},
    "Anti Assignment": {"R-PATTERN-NO-TERMINATION", "R-CUAD-ANTI-ASSIGNMENT"},
    "Audit Rights": {"R-CUAD-AUDIT-RIGHTS"},
    "Cap On Liability": {"R-PATTERN-UNLIMITED-LIABILITY", "R-CUAD-CAP-ON-LIABILITY"},
    "Change Of Control": {"R-CUAD-CHANGE-OF-CONTROL"},
    "Competitive Restriction Exception": {"R-CUAD-COMPETITIVE-RESTRICTION-EXCEPTION"},
    "Covenant Not To Sue": {"R-CUAD-COVENANT-NOT-TO-SUE"},
    "Document Name": {"R-CUAD-DOCUMENT-NAME"},
    "Effective Date": {"R-CUAD-EFFECTIVE-DATE"},
    "Exclusivity": {"R-PATTERN-EXCLUSIVE", "R-CUAD-EXCLUSIVITY"},
    "Expiration Date": {"R-PRESENCE-TERM", "R-CUAD-EXPIRATION-DATE"},
    "Governing Law": {"R-PRESENCE-DISPUTE", "R-CUAD-GOVERNING-LAW"},
    "Insurance": {"R-CUAD-INSURANCE"},
    "IP Ownership Assignment": {"R-PATTERN-IP-ASSIGNMENT", "R-CUAD-IP-OWNERSHIP-ASSIGNMENT"},
    "Irrevocable Or Perpetual License": {"R-CUAD-IRREVOCABLE-PERPETUAL-LICENSE"},
    "Joint Ip Ownership": {"R-PATTERN-IP-ASSIGNMENT", "R-CUAD-JOINT-IP-OWNERSHIP"},
    "Joint IP Ownership": {"R-PATTERN-IP-ASSIGNMENT", "R-CUAD-JOINT-IP-OWNERSHIP"},
    "License Grant": {"R-CUAD-LICENSE-GRANT"},
    "Liquidated Damages": {"R-PATTERN-PENALTY-RATE", "R-CUAD-LIQUIDATED-DAMAGES"},
    "Minimum Commitment": {"R-CUAD-MINIMUM-COMMITMENT"},
    "Most Favored Nation": {"R-CUAD-MOST-FAVORED-NATION"},
    "No Solicit Of Customers": {"R-PATTERN-EXCLUSIVE", "R-CUAD-NO-SOLICIT-CUSTOMERS"},
    "No Solicit Of Employees": {"R-PATTERN-EXCLUSIVE", "R-CUAD-NO-SOLICIT-EMPLOYEES"},
    "Non Compete": {"R-PATTERN-EXCLUSIVE", "R-CUAD-NON-COMPETE"},
    "Non Disparagement": {"R-CUAD-NON-DISPARAGEMENT"},
    "Non Transferable License": {"R-CUAD-NON-TRANSFERABLE-LICENSE"},
    "Notice Period To Terminate Renewal": {
        "R-PATTERN-AUTO-RENEW",
        "R-CUAD-NOTICE-TO-TERMINATE-RENEWAL",
    },
    "Parties": {"R-PRESENCE-PARTIES", "R-CUAD-PARTIES"},
    "Post Termination Services": {"R-CUAD-POST-TERMINATION-SERVICES"},
    "Price Restrictions": {"R-CUAD-PRICE-RESTRICTIONS"},
    "Renewal Term": {"R-PATTERN-AUTO-RENEW", "R-CUAD-RENEWAL-TERM"},
    "Revenue/Profit Sharing": {"R-CUAD-REVENUE-PROFIT-SHARING"},
    "Rofr/Rofo/Rofn": {"R-CUAD-ROFR-ROFO-ROFN"},
    "Source Code Escrow": {"R-CUAD-SOURCE-CODE-ESCROW"},
    "Termination For Convenience": {
        "R-PATTERN-NO-TERMINATION",
        "R-CUAD-TERMINATION-FOR-CONVENIENCE",
    },
    "Third Party Beneficiary": {"R-CUAD-THIRD-PARTY-BENEFICIARY"},
    "Uncapped Liability": {"R-PATTERN-UNLIMITED-LIABILITY", "R-CUAD-UNCAPPED-LIABILITY"},
    "Unlimited/All You Can Eat License": {"R-CUAD-UNLIMITED-ALL-YOU-CAN-EAT-LICENSE"},
    "Volume Restriction": {"R-CUAD-VOLUME-RESTRICTION"},
    "Warranty Duration": {"R-CUAD-WARRANTY-DURATION"},
}


def load_cuad(path: str | Path) -> CUADDataset:
    """Load a CUAD JSON file without converting away from CUAD format."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return CUADDataset.model_validate(data)


def save_cuad(dataset: CUADDataset, path: str | Path) -> None:
    """Write CUAD JSON in the same top-level shape."""
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(
        dataset.model_dump_json(indent=2),
        encoding="utf-8",
    )


def iter_examples(dataset: CUADDataset) -> list[CUADExample]:
    """Flatten CUAD documents into QA examples."""
    examples: list[CUADExample] = []
    for doc in dataset.data:
        for para in doc.paragraphs:
            for qa in para.qas:
                examples.append(
                    CUADExample(
                        title=doc.title,
                        context=para.context,
                        qa_id=qa.id,
                        question=qa.question,
                        category=extract_category(qa.model_dump()),
                        answers=tuple(qa.answers),
                        is_impossible=qa.is_impossible,
                    )
                )
    return examples


def dataset_stats(dataset: CUADDataset) -> dict[str, int]:
    """Return basic CUAD dataset counts."""
    docs = len(dataset.data)
    paragraphs = sum(len(d.paragraphs) for d in dataset.data)
    qas = sum(len(p.qas) for d in dataset.data for p in d.paragraphs)
    answers = sum(len(q.answers) for d in dataset.data for p in d.paragraphs for q in p.qas)
    return {
        "documents": docs,
        "paragraphs": paragraphs,
        "qas": qas,
        "answers": answers,
    }


def extract_category(qa: dict[str, Any]) -> str:
    """Extract CUAD category from common official/derived fields."""
    explicit = qa.get("category")
    if isinstance(explicit, str) and explicit.strip():
        return _normalize_category(explicit)

    qa_id = str(qa.get("id", ""))
    # Common derived ids look like contract__Category or contract::Category.
    for sep in ("__", "::", "||"):
        if sep in qa_id:
            tail = qa_id.rsplit(sep, 1)[-1]
            if tail:
                return _normalize_category(tail)

    question = str(qa.get("question", ""))
    # CUAD questions usually name the category directly in human-readable form.
    for category in sorted(CUAD_CATEGORY_TO_RULE_IDS, key=len, reverse=True):
        if category.lower() in question.lower():
            return category

    return _normalize_category(question[:80] or qa_id)


def mapped_rule_ids(category: str) -> set[str]:
    """Map a CUAD category to project rule ids, if known."""
    return CUAD_CATEGORY_TO_RULE_IDS.get(_normalize_category(category), set())


def _normalize_category(value: str) -> str:
    value = re.sub(r"[_-]+", " ", value).strip()
    value = re.sub(r"\s+", " ", value)
    value = value.title()
    value = value.replace("Ip ", "IP ").replace(" Ip ", " IP ")
    return value.replace("Rofr/Rofo/Rofn", "Rofr/Rofo/Rofn")
