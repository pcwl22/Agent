import io
import json
import sys
from urllib.error import HTTPError

import pytest

from scripts import verify_provider_models as probes


@pytest.mark.parametrize(
    "content,expected,result",
    [
        ('{"id": 7}', {"id": 7}, (True, True)),
        ('{"id": 7.0}', {"id": 7}, (True, False)),
        ('{"id": true}', {"id": 1}, (True, False)),
        ('{"id": 6, "id": 7}', {"id": 7}, (False, False)),
        ('{"id": NaN}', {"id": None}, (False, False)),
        ('```json\n{"id": 7}\n```', {"id": 7}, (False, False)),
    ],
)
def test_exact_schema_and_values(content, expected, result):
    assert probes.exact_json(content, expected) == result


def test_long_probes_have_recoverable_evidence_in_three_regions():
    task = probes.make_probes()["long"]
    lines = task["messages"][1]["content"].splitlines()
    assert task["document_characters"] > 60000
    for name, expected in task["expected"].items():
        assert name in lines[expected["record_id"]]
        assert expected["code"] in lines[expected["record_id"]]
    assert [v["record_id"] for v in task["expected"].values()] == [3, 325, 646]


def test_transport_uses_explicit_headers_and_redacts_credentials(monkeypatch):
    class Response(io.BytesIO):
        status = 200

    class Opener:
        def open(self, request, timeout):
            assert (
                request.get_header("User-agent")
                == "ContractEvidence-ModelDiscovery/1.0"
            )
            assert request.get_header("Authorization") == "Bearer sentinel-key"
            body = json.loads(request.data)
            assert body["response_format"] == {"type": "json_object"}
            return Response(
                json.dumps(
                    {
                        "choices": [
                            {
                                "message": {"content": '{"x":"sentinel-key"}'},
                                "finish_reason": "stop",
                            }
                        ]
                    }
                ).encode()
            )

    monkeypatch.setattr(probes, "build_opener", lambda *_: Opener())
    result = probes.probe(
        "https://example.test/v1/chat/completions",
        "sentinel-key",
        "fake",
        {"messages": [], "expected": {"x": "other"}},
        json_mode=True,
        timeout=1,
    )
    assert not result["passed"]
    assert "sentinel-key" not in json.dumps(result)
    assert result["usage"] is None


def test_error_body_is_not_persisted(monkeypatch):
    class Opener:
        def open(self, request, timeout):
            raise HTTPError(
                request.full_url, 403, "denied", {}, io.BytesIO(b"sensitive echo")
            )

    monkeypatch.setattr(probes, "build_opener", lambda *_: Opener())
    result = probes.probe(
        "https://example.test/v1/chat/completions",
        "key",
        "fake",
        {"messages": [], "expected": {}},
        json_mode=False,
        timeout=1,
    )
    assert result["error"] == "HTTP_403"
    assert "sensitive" not in json.dumps(result)


def test_cli_includes_new_sites_and_skips_explicit_non_text_models(
    tmp_path, monkeypatch
):
    catalog = tmp_path / "catalog.json"
    env_file = tmp_path / ".env"
    output = tmp_path / "run"
    catalog.write_text(
        json.dumps(
            [{"site": 4, "host": "example.test", "models": ["text-model", "tts-model"]}]
        ),
        encoding="utf-8",
    )
    env_file.write_text(
        "网站4_API_URL=https://example.test\n网站4_API_KEY=fake-test-key\n",
        encoding="utf-8",
    )
    seen = []

    def verify(site, model, base, key, tasks, timeout):
        seen.append((site, model, key))
        return {
            "site": site,
            "model": model,
            "short_json": {"passed": True},
            "long_json": {"passed": True},
            "integration_candidate": True,
        }

    monkeypatch.setattr(probes, "verify_one", verify)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "probe",
            "--catalog",
            str(catalog),
            "--env-file",
            str(env_file),
            "--output",
            str(output),
            "--exclude-model",
            "tts-model",
        ],
    )
    probes.main()
    assert seen == [(4, "text-model", "fake-test-key")]
    manifest = json.loads((output / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["model_count"] == 1 and manifest["candidates"] == 1
    assert manifest["skipped"] == [
        {"site": 4, "model": "tts-model", "reason": "EXPLICITLY_EXCLUDED"}
    ]
    assert (output / "probe_script.py").is_file()
    assert all(
        "fake-test-key" not in p.read_text(encoding="utf-8") for p in output.iterdir()
    )
