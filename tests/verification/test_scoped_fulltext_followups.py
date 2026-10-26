"""Independently frozen site groups preserve endpoint and global-stop boundaries."""

import pytest

from app.verification.durable_runner import atomic_json

# The probe script is kept in the gitignored work/ scratch directory, so a clean
# checkout cannot import it. Skip instead of failing collection.
follow = pytest.importorskip(
    "work.run_scoped_fulltext_followups_20261012",
    reason="probe module lives in the local-only work/ directory",
)


@pytest.mark.parametrize(
    "reason,sites",
    [
        ("SERVICE_ERROR_CIRCUIT_OPEN", [2, 3]),
        ("HTTP_401", [2, 3]),
        ("RATE_LIMIT_CIRCUIT_OPEN", [2]),
        ("CREDENTIAL_ECHO", [2]),
    ],
)
def test_only_endpoint_failure_allows_original_unattempted_site_group(
    tmp_path, monkeypatch, reason, sites
):
    root = tmp_path / "followups"
    root.mkdir()
    monkeypatch.setattr(follow, "ROOT", root)
    monkeypatch.setattr(
        follow, "validate", lambda: {"groups": [{"site": 2}, {"site": 3}]}
    )
    atomic_json(root / "plan.json", {"frozen": True})
    monkeypatch.setattr(follow.pilot, "configured", lambda: {2: "site2", 3: "site3"})
    monkeypatch.setattr(follow.time, "sleep", lambda _: None)
    sent = []

    def execute(path, profiles):
        sent.append(next(iter(profiles)))
        assert set(profiles) <= {2, 3} and 1 not in profiles
        return {
            "status": "stopped" if len(sent) == 1 else "finished",
            "reason": reason if len(sent) == 1 else None,
            "accounting": {"recorded_requests": 3},
        }

    monkeypatch.setattr(follow.pilot, "execute", execute)
    follow.execute()
    assert sent == sites
    with pytest.raises(ValueError, match="never resend"):
        follow.execute()


def test_unknown_child_interrupt_blocks_later_site_and_restart(tmp_path, monkeypatch):
    root = tmp_path / "followups"
    root.mkdir()
    monkeypatch.setattr(follow, "ROOT", root)
    atomic_json(root / "plan.json", {"frozen": True})
    monkeypatch.setattr(
        follow, "validate", lambda: {"groups": [{"site": 2}, {"site": 3}]}
    )
    monkeypatch.setattr(follow.pilot, "configured", lambda: {2: "site2", 3: "site3"})
    sent = []

    def interrupt(path, profiles):
        sent.append(next(iter(profiles)))
        raise KeyboardInterrupt()

    monkeypatch.setattr(follow.pilot, "execute", interrupt)
    with pytest.raises(KeyboardInterrupt):
        follow.execute()
    assert (
        sent == [2]
        and follow.pilot.read(root / "collection.json")["status"] == "interrupted"
    )
    with pytest.raises(ValueError, match="never resend"):
        follow.execute()
