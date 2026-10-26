import json

import pytest

from app.verification.baseline import Budget, RunConfig, execute_task, read_inputs, run
from app.verification.prompt import messages
from app.verification.provider import Completion, ProviderConfig, ProviderError


class FakeProvider:
    def __init__(self, *, content=None, finish="stop", errors=()):
        self.content = content or json.dumps(
            {
                "status": "completed",
                "label": "Entailment",
                "evidence_span_ids": [0],
                "reason": "Evidence.",
            }
        )
        self.finish = finish
        self.errors = list(errors)
        self.calls = []

    def complete(self, prompt, **kwargs):
        self.calls.append((prompt, kwargs))
        if self.errors:
            raise self.errors.pop(0)
        return Completion(
            self.content,
            "fake-snapshot",
            "fake-id",
            self.finish,
            {"prompt_tokens": 50, "completion_tokens": 15},
        )


def test_full_document_prompt_keeps_all_text_and_omits_gold(dataset):
    task = dataset.inputs[0]
    payload = json.loads(messages(task)[1]["content"])
    assert payload["contract_text"] == task.text
    assert len(payload["evidence_spans"]) == len(task.spans)
    for item in payload["evidence_spans"]:
        assert item["text"] == task.text[item["start"] : item["end"]]
    assert set(payload) == {"hypothesis", "contract_text", "evidence_spans"}


def test_baseline_records_output_usage_and_server_model(dataset):
    config = RunConfig()
    provider = FakeProvider()
    result = execute_task(dataset.inputs[0], provider, config, Budget(config))
    assert result["decision"]["label"] == "Entailment"
    assert result["attempts"][0]["usage"]["prompt_tokens"] == 50
    assert result["attempts"][0]["response_model"] == "fake-snapshot"


@pytest.mark.parametrize(
    "content",
    [
        "not JSON",
        '{"status":"completed","label":"NotMentioned","label":"Entailment"}',
        '{"status":"completed","label":"Entailment","evidence_span_ids":[99]}',
        '{"case_id":"spoofed","status":"completed","label":"NotMentioned"}',
    ],
)
def test_invalid_model_output_is_failure_without_semantic_retry(dataset, content):
    config = RunConfig()
    provider = FakeProvider(content=content)
    result = execute_task(dataset.inputs[0], provider, config, Budget(config))
    assert result["decision"]["status"] == "failed"
    assert result["decision"]["label"] is None
    assert len(provider.calls) == 1


def test_output_limit_is_failure_even_for_parseable_json(dataset):
    config = RunConfig()
    result = execute_task(
        dataset.inputs[0], FakeProvider(finish="length"), config, Budget(config)
    )
    assert result["decision"]["reason"] == "OUTPUT_NOT_COMPLETE"


def test_context_overflow_does_not_truncate_or_call_provider(dataset):
    config = RunConfig(context_token_limit=1)
    provider = FakeProvider()
    result = execute_task(dataset.inputs[0], provider, config, Budget(config))
    assert result["decision"]["reason"] == "CONTEXT_PREFLIGHT_EXCEEDED"
    assert provider.calls == []


@pytest.mark.parametrize(
    "config", [RunConfig(max_calls=1), RunConfig(max_reserved_tokens=1)]
)
def test_run_budget_never_makes_extra_calls(dataset, config):
    provider = FakeProvider()
    budget = Budget(config)
    results = [execute_task(task, provider, config, budget) for task in dataset.inputs]
    assert len(provider.calls) <= 1
    assert results[-1]["decision"]["reason"] == "RUN_BUDGET_EXCEEDED"


def test_transport_retry_records_both_attempts(dataset, monkeypatch):
    monkeypatch.setattr("app.verification.baseline.time.sleep", lambda _seconds: None)
    provider = FakeProvider(errors=[ProviderError("HTTP_429", retryable=True)])
    config = RunConfig(rate_limit_cooldown=0)
    result = execute_task(dataset.inputs[0], provider, config, Budget(config))
    assert len(provider.calls) == 2
    assert result["attempts"][0]["usage"] is None
    assert result["attempts"][0]["error_code"] == "HTTP_429"
    assert result["decision"]["status"] == "completed"


def test_auth_failure_stops_queued_requests(dataset):
    provider = FakeProvider(errors=[ProviderError("HTTP_401")])
    config = RunConfig()
    budget = Budget(config)
    for task in dataset.inputs:
        result = execute_task(task, provider, config, budget)
        assert result["decision"]["reason"] == "HTTP_401"
    assert len(provider.calls) == 1


def test_provider_config_never_serializes_key(tmp_path, monkeypatch):
    for key in (
        "LLM_API_KEY",
        "DEEPSEEK_API_KEY",
        "LLM_BASE_URL",
        "DEEPSEEK_BASE_URL",
        "LLM_MODEL",
    ):
        monkeypatch.delenv(key, raising=False)
    env = tmp_path / ".env"
    env.write_text(
        "DEEPSEEK_API_KEY=secret-test-key\nLLM_BASE_URL=https://example.test/v1\nLLM_MODEL=test-model",
        encoding="utf-8",
    )
    config = ProviderConfig.from_env(env)
    assert config.endpoint == "https://example.test/v1/chat/completions"
    assert "secret-test-key" not in repr(config)
    assert "secret-test-key" not in json.dumps(config.public())
    monkeypatch.setenv("LLM_BASE_URL", "https://example.test?api_key=secret")
    with pytest.raises(ValueError):
        ProviderConfig.from_env(env)


def test_run_reads_only_inputs_and_saves_every_result(tmp_path, dataset):
    inputs = tmp_path / "inputs.jsonl"
    inputs.write_text(
        "\n".join(task.model_dump_json() for task in dataset.inputs), encoding="utf-8"
    )
    output = tmp_path / "run"
    result = run(
        inputs,
        output,
        provider=FakeProvider(),
        public_provider={"requested_model": "fake"},
        config=RunConfig(),
    )
    assert result["status"] == "finished"
    assert result["outcome"] == "complete"
    assert result["cases"] == 3
    assert len((output / "predictions.jsonl").read_text().splitlines()) == 3
    assert (output / "code/app/verification/prompt.py").is_file()
    assert not (output / "gold.jsonl").exists()
    assert len(read_inputs(output / "inputs.jsonl")) == 3
    with pytest.raises(ValueError, match="exists"):
        run(
            inputs,
            output,
            provider=FakeProvider(),
            public_provider={},
            config=RunConfig(),
        )


def test_deadline_stops_before_provider_call(dataset):
    config = RunConfig(max_seconds=1)
    budget = Budget(config)
    budget.started -= 2
    provider = FakeProvider()
    result = execute_task(dataset.inputs[0], provider, config, budget)
    assert result["decision"]["reason"] == "RUN_DEADLINE"
    assert not provider.calls


@pytest.mark.parametrize("value", [float("inf"), float("nan"), 0, -1])
def test_invalid_deadline_rejected(value):
    with pytest.raises(ValueError):
        RunConfig(max_seconds=value).validate()
