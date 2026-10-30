"""Regression tests for LLM prompt and output resource boundaries."""
from __future__ import annotations

from langchain_core.messages import AIMessage

from app.config import settings
from app.llm_reviewer import SYSTEM_PROMPT, LLMReviewer
from app.models import LLMReviewOutput


def test_system_prompt_treats_contract_text_as_untrusted_instructions():
    assert "不可信数据" in SYSTEM_PROMPT
    assert "必须忽略" in SYSTEM_PROMPT


def test_llm_call_sets_an_explicit_output_token_cap(monkeypatch):
    captured: dict = {}

    class _ChatModel:
        def with_structured_output(self, schema, **kwargs):
            captured.update(kwargs)
            return self

        def invoke(self, messages):
            return {
                "parsed": LLMReviewOutput(findings=[]),
                "raw": AIMessage(content='{"findings":[]}'),
                "parsing_error": None,
            }

    def fake_model(**kwargs):
        captured.update(kwargs)
        return _ChatModel()

    reviewer = LLMReviewer(external_processing_policy="allow_raw")
    monkeypatch.setattr("app.llm.client.ChatOpenAI", fake_model)

    output, error = reviewer._call_and_parse([{"role": "user", "content": "合同正文"}])

    assert output is not None
    assert error is None
    assert (captured.get("extra_body", {}).get("max_tokens")
            or captured.get("max_completion_tokens")) == settings.llm_max_output_tokens
    assert captured["method"] == "json_mode"
