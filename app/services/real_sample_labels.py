"""Canonical identities for governed real-sample label snapshots."""
from __future__ import annotations

from collections.abc import Iterable

from app.rule_artifacts import canonical_sha256
from app.services import dlp


def normalize_rule_ids(values: Iterable[str]) -> list[str]:
    """Return a stable set representation without trusting caller ordering."""
    return sorted(
        {
            normalized
            for value in values
            if (normalized := str(value).strip())
        }
    )


def overlapping_rule_ids(
    expected_rule_ids: Iterable[str],
    must_not_hit: Iterable[str],
) -> list[str]:
    """Return contradictory labels that appear in both positive and negative sets."""
    return sorted(
        set(normalize_rule_ids(expected_rule_ids)).intersection(
            normalize_rule_ids(must_not_hit)
        )
    )


def real_sample_label_fingerprint(
    redacted_text: str,
    expected_rule_ids: Iterable[str],
    must_not_hit: Iterable[str],
) -> str:
    """Identify the effective redacted text and label sets for CAS verification."""
    return canonical_sha256(
        {
            "expected_rule_ids": normalize_rule_ids(expected_rule_ids),
            "must_not_hit": normalize_rule_ids(must_not_hit),
            "redacted_text_sha256": dlp.fingerprint_text(redacted_text),
        }
    )
