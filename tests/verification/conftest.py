"""Run with --confcutdir=tests/verification to avoid legacy API/service fixtures."""

import pytest

from eval.contract_nli.dataset import parse_split


@pytest.fixture
def source_payload():
    # Original synthetic text: no production outputs or public gold copied into tests.
    return {
        "labels": {
            "h1": {"hypothesis": "Disclosure to staff is allowed."},
            "h2": {"hypothesis": "Disclosure to anyone is allowed."},
            "h3": {"hypothesis": "The fee is ten dollars."},
        },
        "documents": [
            {
                "id": 1,
                "file_name": "synthetic.txt",
                "document_type": "synthetic",
                "url": "https://example.test/synthetic",
                "text": "Staff may read. Others may not.",
                "spans": [[0, 15], [16, 31]],
                "annotation_sets": [
                    {
                        "annotations": {
                            "h1": {"choice": "Entailment", "spans": [0]},
                            "h2": {"choice": "Contradiction", "spans": [1]},
                            "h3": {"choice": "NotMentioned", "spans": []},
                        }
                    }
                ],
            }
        ],
    }


@pytest.fixture
def dataset(source_payload):
    return parse_split(source_payload, "dev")
