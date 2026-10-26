import io
import json
from contextlib import nullcontext
from types import SimpleNamespace
from urllib.error import HTTPError

import pytest

from app.verification.provider import ProviderConfig
from scripts import refresh_provider_catalog as catalog


def provider(site=1):
    return ProviderConfig(
        f"https://site{site}.example/v1/chat/completions",
        "catalog-only",
        f"private-value-{site}",
        site,
    )


def opener(body):
    def open_request(request, timeout):
        assert request.get_method() == "GET" and timeout == 20
        assert request.full_url.endswith("/v1/models")
        return nullcontext(io.BytesIO(body))

    return SimpleNamespace(open=open_request)


def test_valid_catalog_sanitizes_metadata_and_deduplicates():
    result = catalog.fetch(
        provider(),
        opener=opener(
            b'{"data":[{"id":"model-b","secret":"ignored"},{"id":"model-a"},{"id":"model-b"}]}'
        ),
    )
    assert result["status"] == "ok" and result["models"] == ["model-a", "model-b"]
    assert "secret" not in json.dumps(result)


@pytest.mark.parametrize(
    "body,code",
    [
        (b'{"data":[{"id":"a"}],"data":[]}', "INVALID_CATALOG"),
        (b'{"data":[{"id":1}]}', "INVALID_CATALOG"),
        (b'{"data":[{"id":""}]}', "INVALID_CATALOG"),
        (b'{"data":{}}', "INVALID_CATALOG"),
        (b"x" * (catalog.LIMIT + 1), "RESPONSE_TOO_LARGE"),
        (b'{"data":[{"id":"private-value-1"}]}', "CREDENTIAL_ECHO"),
        (b'{"data":[{"id":"\\u0070rivate-value-1"}]}', "CREDENTIAL_ECHO"),
    ],
    ids=[
        "duplicate",
        "nonstring",
        "empty",
        "notlist",
        "oversize",
        "echo",
        "escaped_echo",
    ],
)
def test_malformed_and_credential_responses_never_export_raw_body(body, code):
    result = catalog.fetch(provider(), opener=opener(body))
    assert result["error_code"] == code and result["models"] == []
    assert "private-value" not in json.dumps(result)


def test_http_error_has_no_server_body_or_credential_in_output():
    def fail(*args, **kwargs):
        raise HTTPError(
            "https://site1.example/v1/models",
            429,
            "private-value-1",
            {},
            io.BytesIO(b"private-value-1"),
        )

    result = catalog.fetch(provider(), opener=SimpleNamespace(open=fail))
    assert result["error_code"] == "HTTP_429" and "private-value" not in json.dumps(
        result
    )


def test_first_429_stops_sites_without_inference_and_prevents_rerun(tmp_path):
    root = tmp_path / "catalog"
    providers = [provider(1), provider(2)]
    catalog.prepare(root, providers)
    calls = []

    def fetcher(p, **kwargs):
        calls.append(p.site)
        return {
            **catalog.identity(p),
            "status": "error",
            "error_code": "HTTP_429",
            "models": [],
        }

    result = catalog.execute(root, providers, fetcher)
    assert result["status"] == "stopped" and result["unrecorded_sites"] == [2]
    assert calls == [1] and result["inference_calls"] == 0
    with pytest.raises(ValueError, match="cannot be rerun"):
        catalog.execute(root, providers, fetcher)
    assert calls == [1]


def test_unknown_metadata_request_is_not_retried(tmp_path):
    root = tmp_path / "catalog"
    providers = [provider(1)]
    catalog.prepare(root, providers)

    def interrupt(*args, **kwargs):
        raise KeyboardInterrupt()

    with pytest.raises(KeyboardInterrupt):
        catalog.execute(root, providers, interrupt)
    result = json.loads((root / "collection.json").read_text())
    assert (
        result["status"] == "interrupted" and result["metadata_requests_started"] == 1
    )
    with pytest.raises(ValueError, match="cannot be rerun"):
        catalog.execute(root, providers, interrupt)


def test_frozen_snapshot_change_blocks_before_metadata_request(tmp_path):
    root = tmp_path / "catalog"
    providers = [provider(1)]
    catalog.prepare(root, providers)
    (root / "code/scripts/refresh_provider_catalog.py").write_text("changed")
    with pytest.raises(ValueError, match="snapshot changed"):
        catalog.execute(
            root, providers, lambda *args, **kwargs: pytest.fail("unexpected GET")
        )
