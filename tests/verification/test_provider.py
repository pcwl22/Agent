import io
import json
from urllib.error import HTTPError

import pytest

from app.verification import provider
from app.verification.provider import (
    ChatProvider,
    NoRedirect,
    ProviderConfig,
    ProviderError,
)


class Opener:
    def __init__(self, value):
        self.value = value
        self.request = None

    def open(self, request, timeout):
        self.request = request
        if isinstance(self.value, Exception):
            raise self.value
        return io.BytesIO(json.dumps(self.value).encode())


def client(monkeypatch, value):
    opener = Opener(value)
    monkeypatch.setattr(provider, "build_opener", lambda *_handlers: opener)
    return ChatProvider(
        ProviderConfig("https://example.test/chat/completions", "fake", "fake-key")
    ), opener


def test_transport_keeps_raw_output_and_unknown_usage(monkeypatch):
    instance, opener = client(
        monkeypatch,
        {
            "model": "resolved-model",
            "id": "response-id",
            "choices": [{"message": {"content": "{}"}, "finish_reason": "stop"}],
        },
    )
    reply = instance.complete(
        [{"role": "user", "content": "public"}], timeout=1, max_output_tokens=100
    )
    assert reply.usage is None and reply.model == "resolved-model"
    body = json.loads(opener.request.data)
    assert body["response_format"] == {"type": "json_object"}
    assert body["max_tokens"] == 100 and body["temperature"] == 0
    assert opener.request.get_header("Accept") == "application/json"
    assert (
        opener.request.get_header("User-agent") == "ContractEvidence-ModelDiscovery/1.0"
    )


@pytest.mark.parametrize("base", ["https://example.test", "https://example.test/v1/"])
def test_site_config_uses_only_matching_credentials(tmp_path, monkeypatch, base):
    monkeypatch.setenv("LLM_API_KEY", "wrong-generic-key")
    monkeypatch.setenv("LLM_BASE_URL", "https://wrong.test/v1")
    monkeypatch.setenv("LLM_MODEL", "wrong-model")
    monkeypatch.delenv("网站5_API_URL", raising=False)
    monkeypatch.delenv("网站5_API_KEY", raising=False)
    path = tmp_path / ".env"
    path.write_text(
        f"网站1_API_KEY=wrong-site-key\n网站5_API_URL={base}\n网站5_API_KEY=right-site-key\n",
        encoding="utf-8",
    )
    config = ProviderConfig.from_env(path, site=5, model="chosen-model")
    assert config.endpoint == "https://example.test/v1/chat/completions"
    assert config.api_key == "right-site-key" and config.model == "chosen-model"
    assert config.public()["site"] == 5
    assert "right-site-key" not in repr(config) + json.dumps(config.public())
    monkeypatch.setenv("网站5_API_KEY", "environment-key")
    assert (
        ProviderConfig.from_env(path, site=5, model="chosen-model").api_key
        == "environment-key"
    )


def test_missing_site_key_never_falls_back_to_generic(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "unrelated-key")
    monkeypatch.delenv("网站5_API_KEY", raising=False)
    path = tmp_path / ".env"
    path.write_text("网站5_API_URL=https://example.test\n", encoding="utf-8")
    with pytest.raises(ValueError, match="网站5_API_KEY"):
        ProviderConfig.from_env(path, site=5, model="chosen-model")


def test_site_requires_explicit_model_and_valid_https(monkeypatch):
    monkeypatch.setenv("网站5_API_KEY", "fake-key")
    monkeypatch.setenv("网站5_API_URL", "https://example.test")
    monkeypatch.delenv("网站5_MODEL", raising=False)
    with pytest.raises(ValueError, match="--model"):
        ProviderConfig.from_env(site=5)
    monkeypatch.setenv("网站5_API_URL", "https://user:secret@example.test")
    with pytest.raises(ValueError, match="HTTPS"):
        ProviderConfig.from_env(site=5, model="fake-model")
    with pytest.raises(ValueError, match="positive integer"):
        ProviderConfig.from_env(site=0, model="fake-model")


@pytest.mark.parametrize(
    "status,code,retryable",
    [
        (401, "HTTP_401", False),
        (429, "HTTP_429", True),
        (500, "HTTP_500", True),
        (400, "CONTEXT_REJECTED", False),
    ],
)
def test_http_errors_do_not_expose_provider_body(monkeypatch, status, code, retryable):
    body = (
        b"secret-key and submitted text context"
        if status == 400
        else b"secret-key and submitted text"
    )
    instance, _ = client(
        monkeypatch,
        HTTPError("https://example.test", status, "error", {}, io.BytesIO(body)),
    )
    with pytest.raises(ProviderError) as caught:
        instance.complete([], timeout=1, max_output_tokens=100)
    assert caught.value.code == code and caught.value.retryable == retryable
    assert "secret-key" not in str(caught.value)


def test_redirects_are_never_followed():
    assert (
        NoRedirect().redirect_request(None, None, 302, "", {}, "https://elsewhere.test")
        is None
    )


def test_invalid_provider_envelope_is_structured_failure(monkeypatch):
    instance, _ = client(monkeypatch, {"choices": []})
    with pytest.raises(ProviderError, match="INVALID_PROVIDER_RESPONSE"):
        instance.complete([], timeout=1, max_output_tokens=100)


@pytest.mark.parametrize(
    "value,expected",
    [
        ("45", 45),
        ("-1", 0),
        ("NaN", None),
        ("inf", None),
        ("bad", None),
        (None, None),
        ("Thu, 01 Jan 1970 00:00:00 GMT", 0),
    ],
)
def test_retry_after_parsing(value, expected):
    assert provider.retry_after_seconds(value) == expected


def test_429_preserves_safe_retry_after(monkeypatch):
    instance, _ = client(
        monkeypatch,
        HTTPError(
            "https://example.test",
            429,
            "limited",
            {"Retry-After": "75"},
            io.BytesIO(b"secret body"),
        ),
    )
    with pytest.raises(ProviderError) as caught:
        instance.complete([], timeout=1, max_output_tokens=100)
    assert caught.value.retry_after == 75
    assert caught.value.retryable
    assert str(caught.value) == "HTTP_429"
