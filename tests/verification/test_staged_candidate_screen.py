"""Test finite screening, source binding and stop decisions without API calls."""

import pytest

from app.verification.provider import ProviderConfig

# The probe module is kept in the gitignored work/ scratch directory, so a clean
# checkout cannot import it. Skip instead of failing collection.
screen = pytest.importorskip(
    "work.probe_staged_candidates_20261010",
    reason="probe module lives in the local-only work/ directory",
)


@pytest.fixture
def batch(tmp_path, monkeypatch):
    root = tmp_path / "screen"
    monkeypatch.setattr(screen, "ROOT", root)
    configs = {
        s: ProviderConfig(
            f"https://site{s}.example/v1/chat/completions",
            "catalog-only",
            f"private-{s}",
            s,
        )
        for s, _ in screen.PRIORITY
    }
    monkeypatch.setattr(screen, "providers", lambda: configs)
    monkeypatch.setattr(screen.time, "sleep", lambda _: None)
    calls = []

    def fetch(config, **kwargs):
        calls.append(config.site)
        return {
            "site": config.site,
            "endpoint": config.endpoint.removesuffix("chat/completions") + "models",
            "models": [dict(screen.PRIORITY)[config.site]],
            "status": "ok",
            "error_code": None,
        }

    monkeypatch.setattr(screen, "fetch", fetch)
    return root, calls


def test_candidates_are_all_frozen_with_staged_protocol_before_dispatch(batch):
    root, calls = batch
    screen.catalog()
    screen.prepare()
    selected = screen.chain.read(root / "selection.json")["selected"]
    assert calls == [1, 3, 5]
    assert [(r["site"], r["model"]) for r in selected] == screen.PRIORITY
    for row in selected:
        plan = screen.chain.read(screen.Path(row["root"]) / "plan.json")
        assert plan["initial_protocol"] == screen.PROTOCOL
        assert plan["provider"]["transport"]["phase_schema_registry"]
    assert screen.chain.read(root / "screen-plan.json")["max_inference_calls"] == 18


@pytest.mark.parametrize("reason", ["HTTP_429", "CREDENTIAL_ECHO"])
def test_catalog_global_stop_blocks_preparation(batch, monkeypatch, reason):
    root, calls = batch

    def fetch(config, **kwargs):
        calls.append(config.site)
        return {
            "site": config.site,
            "status": "error",
            "error_code": reason,
            "models": [],
        }

    monkeypatch.setattr(screen, "fetch", fetch)
    screen.catalog()
    assert calls == [1]
    assert screen.chain.read(root / "catalog-finished.json")["stop_reason"] == reason
    with pytest.raises(AssertionError):
        screen.prepare()
    assert not (root / "selection.json").exists()


@pytest.mark.parametrize("outcome", ["failure", "success", "429", "echo"])
def test_execution_obeys_declared_global_stop_and_never_restarts(
    batch, monkeypatch, outcome
):
    root, _ = batch
    screen.catalog()
    screen.prepare()
    sent = []

    def execute(path, config):
        sent.append(config.site)
        reason = "RATE_LIMIT_CIRCUIT_OPEN" if outcome == "429" else None
        screen.atomic_json(path / "collection.json", {"reason": reason})
        return {
            "chain_gate_passed": outcome == "success",
            "reason": "CREDENTIAL_ECHO"
            if outcome == "echo"
            else "INVALID_AGENT_ACTION",
        }

    monkeypatch.setattr(screen.chain, "execute", execute)
    screen.execute()
    result = screen.chain.read(root / "screen-result.json")
    assert sent == ([1, 3, 5] if outcome == "failure" else [1])
    assert (
        result["global_stop_reason"]
        == {
            "failure": None,
            "success": "FIRST_ACCEPTED_CHAIN",
            "429": "RATE_LIMIT_CIRCUIT_OPEN",
            "echo": "CREDENTIAL_ECHO",
        }[outcome]
    )
    assert len(result["unrun_candidates"]) == (0 if outcome == "failure" else 2)
    with pytest.raises(AssertionError):
        screen.execute()
    assert len(sent) == (3 if outcome == "failure" else 1)


def test_missing_model_excluded_without_substitution(batch):
    root, _ = batch
    screen.catalog()
    catalogs = screen.chain.read(root / "catalog.json")
    catalogs[0]["models"] = ["not-selected"]
    screen.atomic_json(root / "catalog.json", catalogs)
    screen.prepare()
    result = screen.chain.read(root / "selection.json")
    assert [r["site"] for r in result["selected"]] == [3, 5]
    assert result["excluded"] == [
        {
            "site": 1,
            "model": "mistral-small-latest",
            "reason": "not_in_successful_fresh_catalog",
        }
    ]


def test_source_drift_blocks_every_dispatch(batch, monkeypatch):
    root, _ = batch
    screen.catalog()
    screen.prepare()
    monkeypatch.setattr(screen, "source_hashes", lambda: {"changed": "hash"})
    monkeypatch.setattr(
        screen.chain, "execute", lambda *args: pytest.fail("network dispatch")
    )
    with pytest.raises(AssertionError):
        screen.execute()
    assert not (root / "screen-started.json").exists()


def test_interruption_preserves_active_candidate_and_stops_later_calls(
    batch, monkeypatch
):
    root, _ = batch
    screen.catalog()
    screen.prepare()
    calls = []

    def execute(path, config):
        calls.append(config.site)
        raise KeyboardInterrupt()

    monkeypatch.setattr(screen.chain, "execute", execute)
    with pytest.raises(KeyboardInterrupt):
        screen.execute()
    result = screen.chain.read(root / "screen-result.json")
    assert result["global_stop_reason"] == "UNKNOWN_INFERENCE_INTERRUPTION"
    assert result["interrupted_candidate"]["site"] == 1
    assert [r["site"] for r in result["unrun_candidates"]] == [3, 5]
    assert calls == [1]
    with pytest.raises(AssertionError):
        screen.execute()
    assert calls == [1]
