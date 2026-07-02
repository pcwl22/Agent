"""Tests for CUAD native-format adapter."""
from __future__ import annotations

from app.cuad import dataset_stats, extract_category, iter_examples, load_cuad, mapped_rule_ids


def test_load_cuad_squad_format(tmp_path):
    path = tmp_path / "cuad.json"
    path.write_text(
        """
{
  "version": "mini",
  "data": [
    {
      "title": "contract-a",
      "paragraphs": [
        {
          "context": "This agreement has uncapped liability.",
          "qas": [
            {
              "id": "contract-a__Uncapped Liability",
              "question": "Highlight the parts of the contract that discuss Uncapped Liability.",
              "answers": [{"text": "uncapped liability", "answer_start": 24}]
            }
          ]
        }
      ]
    }
  ]
}
""",
        encoding="utf-8",
    )

    dataset = load_cuad(path)
    assert dataset_stats(dataset) == {
        "documents": 1,
        "paragraphs": 1,
        "qas": 1,
        "answers": 1,
    }
    examples = iter_examples(dataset)
    assert examples[0].category == "Uncapped Liability"
    assert examples[0].answers[0].text == "uncapped liability"


def test_extract_category_and_mapping():
    assert extract_category({"category": "IP Ownership Assignment"}) == "IP Ownership Assignment"
    assert extract_category({"id": "x__Exclusivity", "question": ""}) == "Exclusivity"
    assert "R-PATTERN-UNLIMITED-LIABILITY" in mapped_rule_ids("Uncapped Liability")
    assert "R-CUAD-UNCAPPED-LIABILITY" in mapped_rule_ids("Uncapped Liability")
    assert "R-PATTERN-EXCLUSIVE" in mapped_rule_ids("Exclusivity")
    assert "R-CUAD-EXCLUSIVITY" in mapped_rule_ids("Exclusivity")


def test_real_cuad_category_names_map_to_rules():
    assert "R-PATTERN-IP-ASSIGNMENT" in mapped_rule_ids("IP Ownership Assignment")
    assert "R-CUAD-IP-OWNERSHIP-ASSIGNMENT" in mapped_rule_ids("IP Ownership Assignment")
    assert "R-PATTERN-IP-ASSIGNMENT" in mapped_rule_ids("Joint IP Ownership")
    assert "R-CUAD-JOINT-IP-OWNERSHIP" in mapped_rule_ids("Joint IP Ownership")
    assert "R-PATTERN-EXCLUSIVE" in mapped_rule_ids("Non Compete")
    assert "R-CUAD-NON-COMPETE" in mapped_rule_ids("Non Compete")
    assert "R-PATTERN-NO-TERMINATION" in mapped_rule_ids("Anti Assignment")
    assert "R-CUAD-ANTI-ASSIGNMENT" in mapped_rule_ids("Anti Assignment")
