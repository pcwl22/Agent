"""Prompt and structured model adapter contracts without provider calls."""
from __future__ import annotations

import json

import httpx
from langchain_core.messages import AIMessage
from langchain_openai import ChatOpenAI

from app.config import settings
from app.llm.client import LLMClient
from app.llm.prompt import load_prompt
from app.models import LLMReviewOutput


class _FakeModel:
    def __init__(self, *, parsed=None, error=None):
        self.parsed = parsed
        self.error = error
        self.messages = None
        self.options = None

    def with_structured_output(self, schema, **options):
        assert schema is LLMReviewOutput
        self.options = options
        return self

    def invoke(self, messages):
        self.messages = messages
        return {
            "parsed": self.parsed,
            "parsing_error": self.error,
            "raw": AIMessage(
                content='{"findings": []}',
                usage_metadata={"input_tokens": 13, "output_tokens": 4, "total_tokens": 17},
            ),
        }


def test_versioned_prompt_renders_contract_fields_and_keeps_literal_json():
    prompt = load_prompt("contract_review")
    assert prompt.version == "contract-review-v1"
    messages = prompt.render({"perspective": "中立", "heading": "付款", "text": "期限三十天"})
    assert '"findings"' in messages[0].content
    assert "期限三十天" in messages[1].content
    assert "付款" in messages[1].content


def test_structured_client_returns_parsed_output_and_usage():
    fake = _FakeModel(parsed=LLMReviewOutput(findings=[]))
    reply = LLMClient(fake).invoke_structured(
        "contract_review",
        {"perspective": "中立", "heading": "付款", "text": "期限三十天"},
        LLMReviewOutput,
    )
    assert reply.parsed == LLMReviewOutput(findings=[])
    assert reply.error is None
    assert reply.prompt_tokens == 13
    assert reply.completion_tokens == 4
    assert fake.options == {"method": "json_mode", "include_raw": True}


def test_structured_client_preserves_raw_output_for_retry():
    fake = _FakeModel(error=ValueError("bad json"))
    reply = LLMClient(fake).invoke_messages([{"role": "user", "content": "text"}], LLMReviewOutput)
    assert reply.parsed is None
    assert reply.error == "bad json"
    assert reply.raw_text == '{"findings": []}'


def test_deepseek_request_uses_json_mode_and_max_tokens(monkeypatch):
    payloads = []

    def respond(request):
        payloads.append(json.loads(request.content))
        return httpx.Response(200, json={
            "id": "test-completion", "object": "chat.completion", "created": 1,
            "model": "deepseek-chat", "choices": [{
                "index": 0, "message": {"role": "assistant", "content": '{"findings": []}'},
                "finish_reason": "stop",
            }],
            "usage": {"prompt_tokens": 12, "completion_tokens": 4, "total_tokens": 16},
        })

    transport_client = httpx.Client(transport=httpx.MockTransport(respond))
    monkeypatch.setattr(settings, "llm_api_key", "test-key")
    monkeypatch.setattr(settings, "llm_base_url", "https://api.deepseek.com")
    monkeypatch.setattr(settings, "llm_model", "deepseek-chat")
    monkeypatch.setattr(
        "app.llm.client.ChatOpenAI",
        lambda **kwargs: ChatOpenAI(http_client=transport_client, **kwargs),
    )
    reply = LLMClient().invoke_messages(
        [{"role": "user", "content": "JSON output please"}], LLMReviewOutput
    )
    assert reply.parsed == LLMReviewOutput(findings=[])
    assert payloads[0]["max_tokens"] == settings.llm_max_output_tokens
    assert "max_completion_tokens" not in payloads[0]
    assert payloads[0]["response_format"] == {"type": "json_object"}
