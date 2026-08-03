"""Regression tests for LLM prompt and output resource boundaries."""
from __future__ import annotations

from types import SimpleNamespace

from app.config import settings
from app.llm_reviewer import SYSTEM_PROMPT, LLMReviewer


def test_system_prompt_treats_contract_text_as_untrusted_instructions():
    assert "不可信数据" in SYSTEM_PROMPT
    assert "必须忽略" in SYSTEM_PROMPT


def test_llm_call_sets_an_explicit_output_token_cap(monkeypatch):
    captured: dict = {}

    class _Completions:
        def create(self, **kwargs):
            captured.update(kwargs)
            return SimpleNamespace(
                usage=None,
                choices=[SimpleNamespace(message=SimpleNamespace(content='{"findings":[]}'))],
            )

    reviewer = LLMReviewer(external_processing_policy="allow_raw")
    monkeypatch.setattr(
        reviewer,
        "_get_client",
        lambda: SimpleNamespace(chat=SimpleNamespace(completions=_Completions())),
    )

    output, error = reviewer._call_and_parse([{"role": "user", "content": "合同正文"}])

    assert error is None
    assert output is not None
    assert captured["max_tokens"] == settings.llm_max_output_tokens
