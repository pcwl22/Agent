"""PostgreSQL integration tests for evaluation and runtime rule state."""
from __future__ import annotations

import os
from datetime import datetime, timezone

import pytest


@pytest.fixture
def store():
    database_url = os.getenv("TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("Set TEST_DATABASE_URL to run PostgreSQL evaluation tests")
    from app.postgres_store import PostgresStore

    value = PostgresStore(database_url)
    try:
        yield value
    finally:
        value.close()


def test_postgres_real_sample_crud(store):
    sample_id = "real-postgres-crud"
    store.views.samples.delete_real_sample(sample_id)
    created = {
        "sample_id": sample_id,
        "name": "初始样本",
        "source_label": "integration",
        "redacted_text": "甲方应付款。",
        "expected_rule_ids": ["R-ONE"],
        "must_not_hit": [],
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    store.views.samples.create_real_sample(created)

    updated = store.views.samples.update_real_sample(sample_id, {"name": "更新样本"})
    assert updated is not None
    assert updated["name"] == "更新样本"
    assert updated["redacted_text"] == created["redacted_text"]
    assert any(item["sample_id"] == sample_id for item in store.views.samples.list_real_samples())
    assert store.views.samples.delete_real_sample(sample_id) is True


def test_postgres_real_sample_create_rolls_back_when_atomic_audit_fails(
    store, monkeypatch
):
    from app.postgres_store import AuditWriteError

    sample_id = "real-postgres-audit-rollback"
    store.views.samples.delete_real_sample(sample_id)
    monkeypatch.setattr(
        store._evaluation_repository,
        "_append_audit",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AuditWriteError("injected audit failure")
        ),
    )

    with pytest.raises(AuditWriteError, match="injected audit failure"):
        store.views.samples.create_real_sample_with_audit(
            {
                "sample_id": sample_id,
                "name": "must rollback",
                "source_label": "integration",
                "redacted_text": "甲方应付款。",
                "expected_rule_ids": ["R-ONE"],
                "must_not_hit": [],
                "created_at": datetime.now(timezone.utc).isoformat(),
            },
            {
                "action": "evaluation.real_sample.create",
                "resource_type": "real_sample",
                "resource_id": sample_id,
                "detail": {},
            },
        )

    assert all(item["sample_id"] != sample_id for item in store.views.samples.list_real_samples())


def test_postgres_real_sample_label_fingerprint_compare_and_set(store):
    sample_id = "real-postgres-label-cas"
    original_fingerprint = "1" * 64
    store.views.samples.delete_real_sample(sample_id)
    try:
        store.views.samples.create_real_sample(
            {
                "sample_id": sample_id,
                "name": "并发前名称",
                "source_label": "integration",
                "redacted_text": "甲方应付款。",
                "expected_rule_ids": ["R-ONE"],
                "must_not_hit": [],
                "label_provenance": {
                    "label_fingerprint": original_fingerprint,
                    "status": "provisional",
                },
                "created_at": datetime.now(timezone.utc).isoformat(),
            }
        )

        stale = store.views.samples.update_real_sample_if_label_fingerprint(
            sample_id,
            "0" * 64,
            {"split": "validation"},
        )
        assert stale is None

        updated = store.views.samples.update_real_sample_if_label_fingerprint(
            sample_id,
            original_fingerprint,
            {
                "split": "validation",
                "label_provenance": {
                    "label_fingerprint": original_fingerprint,
                    "status": "verified",
                },
            },
        )
        assert updated is not None
        assert updated["split"] == "validation"
        assert updated["name"] == "并发前名称"
        assert updated["label_provenance"]["status"] == "verified"
    finally:
        store.views.samples.delete_real_sample(sample_id)


def test_postgres_rule_candidate_compare_and_set(store):
    candidate_id = "cand-postgres-cas"
    store.views.rules.delete_rule_candidate(candidate_id)
    store.views.rules.create_rule_candidate(
        {
            "candidate_id": candidate_id,
            "rule_id": "R-ONE",
            "title": "候选",
            "action": "promote",
            "priority": "medium",
            "recommendation": "保留规则",
            "examples": [],
            "status": "open",
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
    )

    accepted = store.views.rules.transition_rule_candidate(candidate_id, "open", "accepted")
    rejected = store.views.rules.transition_rule_candidate(candidate_id, "open", "rejected")

    assert accepted is not None
    assert accepted["status"] == "accepted"
    assert rejected is None


def test_postgres_rule_candidate_cursor_page_is_stable_for_equal_timestamps(store):
    created_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    candidate_ids = ["cand-page-a", "cand-page-b"]
    for candidate_id in candidate_ids:
        store.views.rules.delete_rule_candidate(candidate_id)
        store.views.rules.create_rule_candidate(
            {
                "candidate_id": candidate_id,
                "rule_id": "R-PAGE",
                "title": candidate_id,
                "action": "observe",
                "priority": "low",
                "recommendation": "分页测试",
                "examples": [],
                "status": "pagination-test",
                "created_at": created_at,
            }
        )
    try:
        first = store.views.rules.list_rule_candidates_page("pagination-test", limit=1)
        assert first["has_more"] is True
        second = store.views.rules.list_rule_candidates_page(
            "pagination-test",
            limit=200,
            cursor=first["next_cursor"],
        )
        seen = {
            item["candidate_id"]
            for item in [*first["items"], *second["items"]]
            if item["candidate_id"] in candidate_ids
        }
        assert seen == set(candidate_ids)
    finally:
        for candidate_id in candidate_ids:
            store.views.rules.delete_rule_candidate(candidate_id)


def test_postgres_rule_candidate_create_cannot_reopen_terminal_candidate(store):
    candidate_id = "cand-postgres-terminal-create"
    store.views.rules.delete_rule_candidate(candidate_id)
    original = {
        "candidate_id": candidate_id,
        "rule_id": "R-TERMINAL",
        "title": "原始候选",
        "action": "promote",
        "priority": "medium",
        "recommendation": "保留终态",
        "examples": [],
        "status": "open",
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    store.views.rules.create_rule_candidate(original)
    assert store.views.rules.transition_rule_candidate(candidate_id, "open", "rejected") is not None

    replayed = store.views.rules.create_rule_candidate(
        {**original, "title": "不应覆盖", "status": "open"}
    )

    assert replayed["status"] == "rejected"
    assert replayed["title"] == "原始候选"
    store.views.rules.delete_rule_candidate(candidate_id)


def test_postgres_rule_candidate_create_rolls_back_when_audit_fails(store, monkeypatch):
    from app.postgres_store import AuditWriteError

    candidate_id = "cand-postgres-audit-create-rollback"
    store.views.rules.delete_rule_candidate(candidate_id)
    monkeypatch.setattr(
        store._evaluation_repository,
        "_append_audit",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AuditWriteError("injected candidate audit failure")
        ),
    )

    with pytest.raises(AuditWriteError, match="injected candidate"):
        store.views.rules.create_rule_candidate_with_audit(
            {
                "candidate_id": candidate_id,
                "rule_id": "R-ONE",
                "title": "rollback",
                "action": "promote",
                "priority": "medium",
                "recommendation": "rollback",
                "examples": [],
                "status": "open",
                "created_at": datetime.now(timezone.utc).isoformat(),
            },
            {
                "action": "feedback.rule_candidate.create",
                "resource_type": "rule_candidate",
                "resource_id": candidate_id,
                "detail": {},
            },
        )

    assert all(
        item["candidate_id"] != candidate_id
        for item in store.views.rules.list_rule_candidates("all")
    )


def test_postgres_rule_candidate_transition_rolls_back_when_audit_fails(
    store, monkeypatch
):
    from app.postgres_store import AuditWriteError

    candidate_id = "cand-postgres-audit-transition-rollback"
    store.views.rules.delete_rule_candidate(candidate_id)
    store.views.rules.create_rule_candidate(
        {
            "candidate_id": candidate_id,
            "rule_id": "R-ONE",
            "title": "rollback",
            "action": "promote",
            "priority": "medium",
            "recommendation": "rollback",
            "examples": [],
            "status": "open",
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
    )
    monkeypatch.setattr(
        store._evaluation_repository,
        "_append_audit",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AuditWriteError("injected transition audit failure")
        ),
    )

    with pytest.raises(AuditWriteError, match="injected transition"):
        store.views.rules.transition_rule_candidate_with_audit(
            candidate_id,
            "open",
            "rejected",
            {
                "action": "feedback.rule_candidate.reject",
                "resource_type": "rule_candidate",
                "resource_id": candidate_id,
                "detail": {},
            },
        )

    persisted = next(
        item
        for item in store.views.rules.list_rule_candidates("all")
        if item["candidate_id"] == candidate_id
    )
    assert persisted["status"] == "open"
    store.views.rules.delete_rule_candidate(candidate_id)


def test_postgres_evaluation_run_trend_and_reset(store):
    store.views.evaluation.reset_evaluation_runs()
    store.views.evaluation.record_evaluation_run(
        {
            "created_at": datetime.now(timezone.utc).isoformat(),
            "cases": 2,
            "passed": 1,
            "failed": 1,
            "average_recall": 0.5,
            "missed": 1,
            "violations": 0,
            "unexpected": 0,
        }
    )

    trend = store.views.evaluation.list_evaluation_runs(limit=12)
    assert len(trend) == 1
    assert trend[0]["cases"] == 2
    store.views.evaluation.reset_evaluation_runs()
    assert store.views.evaluation.list_evaluation_runs(limit=12) == []


def test_postgres_rule_runtime_state_uses_revision_cas(store):
    current = store.views.rules.get_rule_runtime_state()
    expected_revision = current["revision"] if current else 0
    saved = store.views.rules.save_rule_runtime_state(
        {
            "version": "runtime-test",
            "contract_type": "general_commercial",
            "aliases": {},
            "rules": [],
        },
        expected_revision=expected_revision,
    )
    assert saved is not None
    assert saved["revision"] == expected_revision + 1
    assert store.views.rules.save_rule_runtime_state(
        {"version": "stale", "contract_type": "general_commercial", "aliases": {}, "rules": []},
        expected_revision=expected_revision,
    ) is None


def test_rule_version_activation_rolls_back_on_stale_runtime_revision(store):
    current = store.views.rules.get_rule_runtime_state()
    expected_revision = current["revision"] if current else 0
    version_id = f"rules-postgres-{expected_revision + 1}"
    stale_version_id = f"rules-postgres-stale-{expected_revision + 1}"
    snapshot = {
        "version": version_id,
        "contract_type": "general_commercial",
        "aliases": {},
        "rules": [],
    }
    version = {
        "version_id": version_id,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "message": "integration",
        "rule_count": 0,
        "snapshot": snapshot,
    }

    activated = store.views.rules.save_rule_version_and_activate(
        version,
        snapshot,
        expected_revision=expected_revision,
    )
    assert activated is not None
    assert activated["active_version_id"] == version_id

    stale_version = dict(version)
    stale_version["version_id"] = stale_version_id
    stale_version["snapshot"] = dict(snapshot, version=stale_version_id)
    assert store.views.rules.save_rule_version_and_activate(
        stale_version,
        stale_version["snapshot"],
        expected_revision=expected_revision,
    ) is None
    assert store.views.rules.get_rule_version_record(stale_version_id) is None


def test_candidate_acceptance_and_rule_activation_are_atomic(store):
    candidate_id = "cand-postgres-atomic-accept"
    store.views.rules.delete_rule_candidate(candidate_id)
    store.views.rules.create_rule_candidate(
        {
            "candidate_id": candidate_id,
            "rule_id": "R-ONE",
            "title": "atomic",
            "action": "promote",
            "priority": "high",
            "recommendation": "atomic",
            "examples": [],
            "status": "open",
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
    )
    current = store.views.rules.get_rule_runtime_state()
    expected_revision = current["revision"] if current else 0
    version_id = f"rules-candidate-{expected_revision + 1}"
    snapshot = {
        "version": version_id,
        "contract_type": "general_commercial",
        "aliases": {},
        "rules": [],
    }
    version = {
        "version_id": version_id,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "message": "candidate",
        "rule_count": 0,
        "snapshot": snapshot,
    }

    result = store.views.rules.accept_rule_candidate_and_activate(
        candidate_id,
        version,
        snapshot,
        expected_revision=expected_revision,
    )
    assert result is not None
    assert result["candidate"]["status"] == "accepted"
    assert store.views.rules.get_rule_version_record(version_id) is not None

    stale_candidate_id = candidate_id + "-stale"
    stale_version_id = version_id + "-stale"
    store.views.rules.create_rule_candidate(dict(result["candidate"], candidate_id=stale_candidate_id, status="open"))
    stale_version = dict(version, version_id=stale_version_id)
    stale_version["snapshot"] = dict(snapshot, version=stale_version_id)
    assert store.views.rules.accept_rule_candidate_and_activate(
        stale_candidate_id,
        stale_version,
        stale_version["snapshot"],
        expected_revision=expected_revision,
    ) is None
    stale = next(
        item for item in store.views.rules.list_rule_candidates("all")
        if item["candidate_id"] == stale_candidate_id
    )
    assert stale["status"] == "open"
    assert store.views.rules.get_rule_version_record(stale_version_id) is None
