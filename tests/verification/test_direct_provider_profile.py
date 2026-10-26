from scripts.check_direct_provider import load


def test_blank_key_blocks_even_when_unrelated_environment_has_credentials(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("LLM_API_KEY", "unrelated-env-key")
    path = tmp_path / "profile"
    path.write_text(
        "LLM_BASE_URL=https://api.deepseek.com\nLLM_MODEL=deepseek-flash\nLLM_API_KEY=\n"
    )
    config, result = load(path)
    assert (
        config is None
        and result["missing"] == ["LLM_API_KEY"]
        and result["api_calls"] == 0
    )


def test_complete_profile_is_not_claimed_as_verified(tmp_path):
    path = tmp_path / "profile"
    path.write_text(
        "LLM_BASE_URL=https://api.deepseek.com\nLLM_MODEL=deepseek-flash\nLLM_API_KEY=private-example-key\n"
    )
    config, result = load(path)
    assert config.endpoint == "https://api.deepseek.com/chat/completions"
    assert result["configuration_complete"] and not result["inference_verified"]
    assert "private-example-key" not in str(result)


def test_credentials_in_url_are_not_exported(tmp_path):
    path = tmp_path / "profile"
    path.write_text(
        "LLM_BASE_URL=https://user:private-example-key@example.test\nLLM_MODEL=model\nLLM_API_KEY=private-example-key\n"
    )
    config, result = load(path)
    assert config is None and result["error_code"] == "INVALID_DIRECT_PROFILE"
    assert "private-example-key" not in str(result)


def test_environment_interpolation_cannot_supply_a_hidden_key(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "unrelated-env-key")
    path = tmp_path / "profile"
    path.write_text(
        "LLM_BASE_URL=https://api.deepseek.com\nLLM_MODEL=deepseek-flash\nLLM_API_KEY=${LLM_API_KEY}\n"
    )
    config, result = load(path)
    assert config is None and result["error_code"] == "INVALID_DIRECT_PROFILE"
    assert "unrelated-env-key" not in str(result)
