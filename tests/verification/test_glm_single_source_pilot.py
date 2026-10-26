"""GLM opt-in exact candidate; same prompt/cohort/budget, no model rotation."""

from pathlib import Path

import pytest
from test_flat_citation_pilot import factory, prepared
from test_flat_citations import action

from app.verification import flat_citations as flat
from app.verification import single_source as single
from app.verification.provider import ProviderConfig, ProviderError
from scripts import run_flat_citation_pilot as pilot
from scripts import run_scoped_fulltext_pilot as baseline
from scripts import run_single_source_pilot as cli

__all__ = ["prepared"]


@pytest.fixture
def glm_prepared(prepared):
    old, grok, tasks = prepared
    dataset = Path(pilot.read(old / "plan.json")["dataset"])
    source = old.parent / "both-catalog"
    baseline.catalog(
        source,
        {2: grok},
        lambda p, **kw: {
            **baseline.identity(p),
            "status": "ok",
            "error_code": None,
            "models": ["grok-4.3", "glm-5.3"],
        },
    )
    baseline.prepare(source, dataset, {2: grok})
    glm = ProviderConfig(grok.endpoint, "glm-5.3", grok.api_key, 2)
    root, reference = old.parent / "glm", old.parent / "grok-single"
    gp = pilot.prepare(reference, source, grok, source_protocol=single.VERSION)
    plan = pilot.prepare(root, source, glm, source_protocol=single.VERSION)
    assert (
        plan["case_ids"] == gp["case_ids"]
        and plan["inputs_sha256"] == gp["inputs_sha256"]
    )
    assert plan["config"] == gp["config"] and plan["settings"] == gp["settings"]
    assert plan["provider"]["transport"] == gp["provider"]["transport"]
    assert plan["candidate_scope"]["selected_requested_family"] == "glm"
    return root, reference, source, glm, grok, tasks


def test_glm_same_protocol_executes_and_twice_replays_all_seven(
    glm_prepared, monkeypatch
):
    root, _, _, glm, _, tasks = glm_prepared
    original, sent = Path.read_bytes, []

    def no_gold(path):
        assert path.name != "gold.jsonl"
        return original(path)

    with monkeypatch.context() as guard:
        guard.setattr(Path, "read_bytes", no_gold)
        pilot.execute(root, glm, factory([action(t) for t in tasks], sent))
    summary = pilot.audit(root, root / "analysis")
    assert summary["provider"]["requested_model"] == "glm-5.3"
    assert (
        summary["public_completed"] == summary["label_correct"] == 6 and len(sent) == 7
    )
    assert summary == pilot.audit(root, root / "recheck")


def test_grok_profile_cannot_execute_glm_frozen_plan(glm_prepared):
    root, _, _, _, grok, _ = glm_prepared
    sent = []
    with pytest.raises(ValueError, match="profile changed"):
        pilot.execute(root, grok, factory([], sent))
    assert not sent and not (root / "journal.sqlite3").exists()


@pytest.mark.parametrize("code", ["HTTP_429", "HTTP_401", "CREDENTIAL_ECHO"])
def test_glm_stop_does_not_rotate_to_grok_and_keeps_denominator(glm_prepared, code):
    root, _, _, glm, _, tasks = glm_prepared
    sent = []
    pilot.execute(root, glm, factory([action(tasks[0]), ProviderError(code)], sent))
    summary = pilot.audit(root, root / "analysis")
    assert len(sent) == 2 and summary["metrics"]["status_counts"] == {
        "failed": 1,
        "missing": 5,
    }
    with pytest.raises(ValueError, match="never resend"):
        pilot.execute(root, glm, factory([], sent))


def test_glm_short_failure_blocks_public(glm_prepared):
    root, _, _, glm, _, _ = glm_prepared
    sent = []
    pilot.execute(root, glm, factory([{"answer": action()}], sent))
    summary = pilot.audit(root, root / "analysis")
    assert not summary["smoke_gate_passed"] and summary["metrics"]["status_counts"] == {
        "missing": 6
    }
    assert len(sent) == 1


def test_glm_unsupported_for_legacy_flat_protocol(glm_prepared):
    root, _, source, glm, _, _ = glm_prepared
    target = root.parent / "not-allowed"
    with pytest.raises(ValueError, match="fixed site2 protocol candidate"):
        pilot.prepare(target, source, glm, source_protocol=flat.VERSION)
    assert not target.exists()


def test_cli_glm_opt_in_records_exact_model(glm_prepared, monkeypatch, capsys):
    root, _, source, glm, _, _ = glm_prepared
    target = root.parent / "cli-glm"
    called = []

    def load(env_file, *, model, site):
        called.append((model, site))
        return glm

    monkeypatch.setattr(cli.ProviderConfig, "from_env", load)
    monkeypatch.setattr(
        "sys.argv",
        [
            "pilot",
            "prepare",
            "--model",
            "glm-5.3",
            "--source",
            str(source),
            "--output",
            str(target),
        ],
    )
    cli.main()
    assert (
        called == [("glm-5.3", 2)]
        and pilot.read(target / "plan.json")["provider"]["requested_model"] == "glm-5.3"
    )
    assert glm.api_key not in capsys.readouterr().out


def test_cli_forbidden_family_rejected_before_profile_read(monkeypatch, tmp_path):
    monkeypatch.setattr(
        cli.ProviderConfig,
        "from_env",
        lambda *a, **kw: pytest.fail("read profile before scope rejection"),
    )
    target = tmp_path / "forbidden"
    monkeypatch.setattr(
        "sys.argv",
        [
            "pilot",
            "prepare",
            "--model",
            "mistral-small-latest",
            "--output",
            str(target),
        ],
    )
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 2 and not target.exists()
