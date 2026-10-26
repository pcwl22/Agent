"""Verify finite candidate scheduling and global stops without external requests."""

import pytest

from app.verification.provider import ProviderConfig

# The probe module is kept in the gitignored work/ scratch directory, so a clean
# checkout cannot import it. Skip instead of failing collection.
screen = pytest.importorskip(
    "work.probe_env_native_candidates_20261010",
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
            f"private-site-{s}",
            s,
        )
        for s in (1, 2, 3)
    }
    monkeypatch.setattr(screen, "providers", lambda: configs)
    calls = []

    def fetch(config, **kwargs):
        calls.append(config.site)
        model = {1: "mistral-small-latest", 2: "glm-5.3", 3: "glm-4.6"}[config.site]
        return {
            "site": config.site,
            "endpoint": config.endpoint.removesuffix("chat/completions") + "models",
            "models": [model],
            "status": "ok",
            "error_code": None,
        }

    monkeypatch.setattr(screen, "fetch", fetch)
    monkeypatch.setattr(screen.time, "sleep", lambda *args: None)
    return root, calls


def test_predeclared_models_are_frozen_in_priority_order(batch):
    root, calls = batch
    screen.catalog()
    screen.prepare()
    selection = screen.chain.read(root / "selection.json")
    assert calls == [1, 2, 3]
    assert [(r["site"], r["model"]) for r in selection["selected"]] == screen.PRIORITY
    assert selection["api_calls"] == 0
    assert all(
        screen.digest(screen.Path(row["root"]) / "plan.json") == row["plan_sha256"]
        for row in selection["selected"]
    )


def test_catalog_429_stops_remaining_sites_and_inference(batch, monkeypatch):
    root, calls = batch

    def limited(config, **kwargs):
        calls.append(config.site)
        return {
            "site": config.site,
            "status": "error",
            "error_code": "HTTP_429",
            "models": [],
        }

    monkeypatch.setattr(screen, "fetch", limited)
    screen.catalog()
    assert calls == [1]
    assert screen.chain.read(root / "catalog-finished.json")["stopped"] is True
    with pytest.raises(AssertionError):
        screen.prepare()
    assert not (root / "selection.json").exists()


@pytest.mark.parametrize("limited", [False, True])
def test_native_429_stops_screen_but_protocol_failure_is_recorded_per_candidate(
    batch, monkeypatch, limited
):
    root, _ = batch
    screen.catalog()
    screen.prepare()
    sent = []

    def execute(path, config):
        sent.append(config.site)
        reason = "RATE_LIMIT_CIRCUIT_OPEN" if limited else None
        screen.atomic_json(path / "collection.json", {"reason": reason})
        return {
            "chain_gate_passed": False,
            "reason": "HTTP_429" if limited else "NATIVE_ACTION_REJECTED",
        }

    monkeypatch.setattr(screen.chain, "execute", execute)
    screen.execute()
    result = screen.chain.read(root / "screen-result.json")
    assert sent == ([3] if limited else [3, 2, 1])
    assert len(result["unrun_candidates"]) == (2 if limited else 0)
    assert result["role_effect_evaluation_available"] is False
    with pytest.raises(AssertionError):
        screen.execute()
    assert len(sent) == (1 if limited else 3)


def test_unavailable_priority_is_excluded_without_replacement(batch):
    root, _ = batch
    screen.catalog()
    catalogs = screen.chain.read(root / "catalog.json")
    catalogs[-1]["models"] = ["different-model"]
    screen.atomic_json(root / "catalog.json", catalogs)
    screen.prepare()
    result = screen.chain.read(root / "selection.json")
    assert [r["site"] for r in result["selected"]] == [2, 1]
    assert result["excluded"] == [
        {"site": 3, "model": "glm-4.6", "reason": "not_in_successful_fresh_catalog"}
    ]


def test_source_change_prevents_any_candidate_send(batch, monkeypatch):
    root, _ = batch
    screen.catalog()
    screen.prepare()
    monkeypatch.setattr(screen, "source_hashes", lambda: {"changed": "digest"})
    monkeypatch.setattr(
        screen.chain, "execute", lambda *args: pytest.fail("network dispatch")
    )
    with pytest.raises(AssertionError):
        screen.execute()
    assert not (root / "screen-started.json").exists()
