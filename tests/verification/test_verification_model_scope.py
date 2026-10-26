"""Requested-family gates reject out-of-scope CLI runs before any dispatch."""

import json

import pytest

from app.verification.provider import ProviderConfig
from scripts import probe_direct_action_chain as chain
from scripts import run_coordinate_contract_pilot as pilot
from scripts import verification_model_scope as scope


@pytest.mark.parametrize(
    "model,family",
    [
        ("deepseek-v4.1-flash", "deepseek"),
        ("DeepSeek/DeepSeek-R1", "deepseek"),
        ("qwen3.8-27b-262k", "qwen"),
        ("Qwen/Qwen3-32B", "qwen"),
        ("GLM-5.3", "glm"),
        ("grok-4.3", "grok"),
        ("gemini-3.1-pro", "gemini"),
    ],
)
def test_allowed_requested_families_are_recognized_without_authentication_claim(
    model, family
):
    assert scope.family(model) == family
    assert scope.policy(model)["selected_requested_family"] == family


@pytest.mark.parametrize(
    "model",
    [
        "mistral-small-latest",
        "kimi-k3",
        "mimo-v2.6-flash",
        "gpt-oss-120b",
        "space-bunny",
        "not-glm-5",
        "gemma-4",
        "qwenish",
        "",
        None,
        " glm-5 ",
    ],
)
def test_unrelated_unknown_and_fuzzy_aliases_rejected(model):
    assert scope.family(model) is None
    with pytest.raises(ValueError, match="MODEL_FAMILY_NOT_ALLOWED"):
        scope.policy(model)


@pytest.mark.parametrize("module", [chain, pilot])
@pytest.mark.parametrize("phase", ["prepare", "execute"])
def test_disallowed_cli_model_stops_before_preparation_or_sending(
    tmp_path, monkeypatch, capsys, module, phase
):
    config = ProviderConfig(
        "https://example.invalid/v1/chat/completions",
        "mistral-small-latest",
        "private-key",
    )
    monkeypatch.setattr(
        module, "load", lambda _: (config, {"configuration_complete": True})
    )
    monkeypatch.setattr(
        module, "prepare", lambda *a, **k: pytest.fail("disallowed preparation")
    )
    monkeypatch.setattr(
        module, "execute", lambda *a, **k: pytest.fail("disallowed network dispatch")
    )
    root = tmp_path / "absent"
    monkeypatch.setattr(
        "sys.argv", ["probe", phase, "--output", str(root), "--env-file", "unused.env"]
    )
    assert module.main() == 2
    result = json.loads(capsys.readouterr().out)
    assert result == scope.rejection() and result["api_calls"] == 0
    assert not root.exists() and "private-key" not in json.dumps(result)


@pytest.mark.parametrize("module", [chain, pilot])
def test_allowed_cli_freezes_scope_and_does_not_rotate_model(
    tmp_path, monkeypatch, module
):
    config = ProviderConfig(
        "https://example.invalid/v1/chat/completions", "qwen3-test", "private-key"
    )
    monkeypatch.setattr(
        module, "load", lambda _: (config, {"configuration_complete": True})
    )
    calls = []

    def prepare(*args, **kwargs):
        calls.append(kwargs)
        assert kwargs["candidate_scope"] == scope.policy(config.model)
        return {"order": [1], "max_inference_calls": 6}

    monkeypatch.setattr(module, "prepare", prepare)
    monkeypatch.setattr(
        "sys.argv",
        [
            "probe",
            "prepare",
            "--output",
            str(tmp_path / "run"),
            "--env-file",
            "unused.env",
        ],
    )
    assert module.main() == 0 and len(calls) == 1


def test_scope_policy_and_code_are_included_in_frozen_preparation(tmp_path):
    config = ProviderConfig(
        "https://example.invalid/v1/chat/completions", "glm-offline", "private-key"
    )
    root = tmp_path / "run"
    selected = scope.policy(config.model)
    plan = chain.prepare(
        root, chain.make_provider(config).public(), candidate_scope=selected
    )
    assert plan["candidate_scope"] == selected
    assert "scripts/verification_model_scope.py" in plan["sources"]
    assert (root / "code/scripts/verification_model_scope.py").is_file()
    assert chain.validate(root, current=True) == plan
