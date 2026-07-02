"""Tests for model-based CUAD span extraction."""
from __future__ import annotations

import json
from types import SimpleNamespace

from app.cuad_span_extractor import CUADSpanExtractor


class FakeCompletions:
    def __init__(self, payload: dict):
        self.payload = payload

    def create(self, **kwargs):
        return SimpleNamespace(
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(content=json.dumps(self.payload))
                )
            ]
        )


class FakeClient:
    def __init__(self, payload: dict):
        self.chat = SimpleNamespace(completions=FakeCompletions(payload))


class FailingCompletions:
    def create(self, **kwargs):
        raise RuntimeError("network unavailable")


class FailingClient:
    def __init__(self):
        self.chat = SimpleNamespace(completions=FailingCompletions())


def test_span_extractor_offsets_exact_model_quote():
    context = (
        "Either party may terminate this Agreement without cause at any time "
        "effective upon thirty days written notice."
    )
    quote = "terminate this Agreement without cause at any time"
    extractor = CUADSpanExtractor(
        client=FakeClient(
            {
                "category": "Termination For Convenience",
                "has_answer": True,
                "spans": [
                    {
                        "text": quote,
                        "confidence": 0.91,
                        "rationale": "The clause permits termination without cause.",
                    }
                ],
            }
        ),
        enabled=True,
    )

    result = extractor.extract(
        context=context,
        category="Termination For Convenience",
        question="Highlight termination for convenience language.",
    )

    assert result.has_answer is True
    assert result.spans[0].text == quote
    assert result.spans[0].answer_start == context.index(quote)
    assert context[result.spans[0].answer_start : result.spans[0].answer_end] == quote


def test_span_extractor_drops_hallucinated_quote():
    extractor = CUADSpanExtractor(
        client=FakeClient(
            {
                "category": "Most Favored Nation",
                "has_answer": True,
                "spans": [
                    {
                        "text": "not in the contract",
                        "confidence": 0.8,
                        "rationale": "Bad quote.",
                    }
                ],
            }
        ),
        enabled=True,
    )

    result = extractor.extract(
        context="The price is fixed for one year.",
        category="Most Favored Nation",
        question="Highlight MFN language.",
    )

    assert result.has_answer is False
    assert result.spans == []


def test_span_extractor_maps_quote_with_normalized_whitespace():
    context = "The Company  reserves   the right to increase\nor decrease the price."
    quote = "The Company reserves the right to increase or decrease the price."
    extractor = CUADSpanExtractor(
        client=FakeClient(
            {
                "category": "Price Restrictions",
                "has_answer": True,
                "spans": [{"text": quote, "confidence": 0.88, "rationale": "Price changes are restricted."}],
            }
        ),
        enabled=True,
    )

    result = extractor.extract(
        context=context,
        category="Price Restrictions",
        question="Highlight price restriction language.",
    )

    assert result.has_answer is True
    assert result.spans[0].answer_start == 0
    assert context[result.spans[0].answer_start : result.spans[0].answer_end] == context


def test_span_extractor_disabled_returns_empty_result():
    result = CUADSpanExtractor(enabled=False).extract(
        context="Either party may terminate without cause.",
        category="Termination For Convenience",
        question="Highlight termination language.",
    )

    assert result.category == "Termination For Convenience"
    assert result.has_answer is False
    assert result.spans == []


def test_span_extractor_model_failure_degrades_to_empty_result():
    result = CUADSpanExtractor(client=FailingClient(), enabled=True).extract(
        context="Either party may terminate without cause.",
        category="Termination For Convenience",
        question="Highlight termination language.",
    )

    assert result.category == "Termination For Convenience"
    assert result.has_answer is False
    assert result.spans == []
