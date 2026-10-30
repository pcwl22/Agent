"""SDD/TDD contracts for enterprise real-sample label governance."""
from __future__ import annotations

from app.ports.views import attach_aggregate_views

from datetime import datetime
from types import SimpleNamespace

from fastapi.testclient import TestClient

from app import api, dependencies
from app.auth import ActorContext, get_actor_context
from app.postgres_store import AuditWriteError
from app.schemas import RealSampleItem
from app.services.real_sample_labels import real_sample_label_fingerprint


class GovernanceStore:
    def __init__(self) -> None:
        self.samples: dict[str, dict] = {}
        self.logs: list[tuple[tuple, dict]] = []
        attach_aggregate_views(self)

    def create_real_sample(self, sample: dict) -> dict:
        self.samples[str(sample["sample_id"])] = dict(sample)
        return dict(sample)

    def list_real_samples(self) -> list[dict]:
        return list(self.samples.values())

    def update_real_sample(self, sample_id: str, updates: dict) -> dict | None:
        if sample_id not in self.samples:
            return None
        self.samples[sample_id].update(updates)
        return dict(self.samples[sample_id])

    def update_real_sample_if_label_fingerprint(
        self,
        sample_id: str,
        expected_label_fingerprint: str,
        updates: dict,
    ) -> dict | None:
        current = self.samples.get(sample_id)
        if current is None:
            return None
        if (current.get("label_provenance") or {}).get(
            "label_fingerprint"
        ) != expected_label_fingerprint:
            return None
        current.update(updates)
        return dict(current)

    def add_audit(self, *args, **kwargs) -> None:
        self.logs.append((args, kwargs))


class AtomicAuditFailureStore(GovernanceStore):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        attach_aggregate_views(self)
    def create_real_sample_with_audit(self, sample: dict, audit: dict) -> dict:
        raise AuditWriteError("injected audit failure")


def _actor(actor_id: str, *, roles: set[str], scopes: set[str]) -> ActorContext:
    return ActorContext(
        actor_id=actor_id,
        tenant_id="default",
        credential_id=f"credential-{actor_id}",
        roles=frozenset(roles),
        scopes=frozenset(scopes),
        auth_method="test",
    )


def _use_actor(actor: ActorContext) -> None:
    api.app.dependency_overrides[get_actor_context] = lambda: actor


def _client(store: GovernanceStore, actor: ActorContext) -> TestClient:
    dependencies.set_store_override(store)
    _use_actor(actor)
    return TestClient(api.app)


def _cleanup() -> None:
    api.app.dependency_overrides.pop(get_actor_context, None)
    dependencies.reset_overrides()


def _verified_payload(sample_id: str, *, split: str = "validation") -> dict:
    text = f"{sample_id} 甲方应在90日内付款。"
    labeled_at = "2026-07-10T00:00:00+00:00"
    return {
        "sample_id": sample_id,
        "name": sample_id,
        "source_label": "manual",
        "redacted_text": text,
        "expected_rule_ids": ["R-PAYMENT"],
        "must_not_hit": [],
        "example_fingerprints": [],
        "source_refs": [],
        "split": split,
        "label_provenance": {
            "policy": "complete",
            "status": "verified",
            "source": "manual",
            "derived_from_prediction": False,
            "label_fingerprint": real_sample_label_fingerprint(
                text, ["R-PAYMENT"], []
            ),
            "labeled_by": "maker-1",
            "labeled_at": labeled_at,
            "verified_by": "curator-1",
            "verified_at": "2026-07-10T00:05:00+00:00",
        },
        "created_at": labeled_at,
    }


def test_label_fingerprint_is_order_and_duplicate_stable_but_content_sensitive():
    first = real_sample_label_fingerprint(
        "甲方应在 90 日内付款。",
        ["R-TWO", "R-ONE", "R-ONE"],
        ["R-THREE"],
    )
    reordered = real_sample_label_fingerprint(
        "甲方应在 90 日内付款。",
        ["R-ONE", "R-TWO"],
        ["R-THREE", "R-THREE"],
    )
    changed_text = real_sample_label_fingerprint(
        "甲方应在 30 日内付款。",
        ["R-ONE", "R-TWO"],
        ["R-THREE"],
    )

    assert len(first) == 64
    assert first == reordered
    assert first != changed_text


def test_manual_create_records_authenticated_labeler_and_audit_actor():
    store = GovernanceStore()
    maker = _actor(
        "maker-1", roles={"contract_reviewer"}, scopes={"evaluation:write"}
    )
    client = _client(store, maker)
    try:
        response = client.post(
            "/evaluation/real-samples",
            json={
                "name": "manual",
                "text": "联系人13812345678，甲方应在90日内付款。",
                "expected_rule_ids": ["R-PAYMENT"],
            },
        )
        assert response.status_code == 200, response.text
        sample = response.json()
        provenance = sample["label_provenance"]
        assert provenance["labeled_by"] == "maker-1"
        assert datetime.fromisoformat(provenance["labeled_at"]).tzinfo is not None
        assert provenance["label_fingerprint"] == real_sample_label_fingerprint(
            sample["redacted_text"], sample["expected_rule_ids"], sample["must_not_hit"]
        )
        audit_payload = store.logs[-1][0][3]
        assert audit_payload["actor_id"] == "maker-1"
    finally:
        _cleanup()


def test_real_sample_create_returns_503_and_does_not_write_when_atomic_audit_fails():
    store = AtomicAuditFailureStore()
    maker = _actor(
        "maker-1", roles={"contract_reviewer"}, scopes={"evaluation:write"}
    )
    client = _client(store, maker)
    try:
        response = client.post(
            "/evaluation/real-samples",
            json={
                "name": "must-rollback",
                "text": "甲方应在90日内付款。",
                "expected_rule_ids": ["R-PAYMENT"],
            },
        )

        assert response.status_code == 503
        assert store.samples == {}
        assert store.logs == []
    finally:
        _cleanup()


def test_verify_requires_current_fingerprint_and_independent_checker():
    store = GovernanceStore()
    maker = _actor(
        "maker-1",
        roles={"evaluation_curator"},
        scopes={"evaluation:write", "evaluation:verify"},
    )
    client = _client(store, maker)
    try:
        created = client.post(
            "/evaluation/real-samples",
            json={
                "name": "maker-checker",
                "text": "甲方应在90日内付款。",
                "expected_rule_ids": ["R-PAYMENT"],
                "review_perspective": "party_a",
            },
        )
        assert created.status_code == 200, created.text
        sample = created.json()
        url = f"/evaluation/real-samples/{sample['sample_id']}/verify"

        missing = client.post(url, json={"split": "validation"})
        assert missing.status_code == 422

        stale = client.post(
            url,
            json={"split": "validation", "expected_label_fingerprint": "0" * 64},
        )
        assert stale.status_code == 409
        assert store.samples[sample["sample_id"]]["split"] == "quarantine"

        same_actor = client.post(
            url,
            json={
                "split": "validation",
                "expected_label_fingerprint": sample["label_provenance"][
                    "label_fingerprint"
                ],
                "expected_review_perspective": "party_b",
            },
        )
        assert same_actor.status_code == 409
        assert "审查视角已变化" in same_actor.json()["detail"]

        same_actor = client.post(
            url,
            json={
                "split": "validation",
                "expected_label_fingerprint": sample["label_provenance"][
                    "label_fingerprint"
                ],
                "expected_review_perspective": "party_a",
            },
        )
        assert same_actor.status_code == 409

        _use_actor(
            _actor(
                "curator-2",
                roles={"evaluation_curator"},
                scopes={"evaluation:verify"},
            )
        )
        verified = client.post(
            url,
            json={
                "split": "validation",
                "expected_label_fingerprint": sample["label_provenance"][
                    "label_fingerprint"
                ],
                "expected_review_perspective": "party_a",
            },
        )
        assert verified.status_code == 200, verified.text
        provenance = verified.json()["label_provenance"]
        assert provenance["labeled_by"] == "maker-1"
        assert provenance["verified_by"] == "curator-2"
    finally:
        _cleanup()


def test_verify_cas_rejects_a_label_change_between_read_and_write():
    class RacingStore(GovernanceStore):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            attach_aggregate_views(self)
        def update_real_sample_if_label_fingerprint(
            self,
            sample_id: str,
            expected_label_fingerprint: str,
            updates: dict,
        ) -> dict | None:
            current = self.samples[sample_id]
            replacement_text = "甲方应在30日内付款。"
            replacement_fingerprint = real_sample_label_fingerprint(
                replacement_text, ["R-PAYMENT"], []
            )
            current.update(
                {
                    "redacted_text": replacement_text,
                    "split": "quarantine",
                    "label_provenance": {
                        "policy": "partial",
                        "status": "provisional",
                        "source": "manual",
                        "derived_from_prediction": False,
                        "label_fingerprint": replacement_fingerprint,
                        "labeled_by": "editor-2",
                        "labeled_at": "2026-07-10T00:10:00+00:00",
                        "verified_by": None,
                        "verified_at": None,
                    },
                }
            )
            return None

    store = RacingStore()
    maker = _actor(
        "maker-1", roles={"contract_reviewer"}, scopes={"evaluation:write"}
    )
    client = _client(store, maker)
    try:
        created = client.post(
            "/evaluation/real-samples",
            json={
                "name": "race",
                "text": "甲方应在90日内付款。",
                "expected_rule_ids": ["R-PAYMENT"],
            },
        ).json()
        _use_actor(
            _actor(
                "curator-2",
                roles={"evaluation_curator"},
                scopes={"evaluation:verify"},
            )
        )
        response = client.post(
            f"/evaluation/real-samples/{created['sample_id']}/verify",
            json={
                "split": "validation",
                "expected_label_fingerprint": created["label_provenance"][
                    "label_fingerprint"
                ],
            },
        )
        assert response.status_code == 409
        persisted = store.samples[created["sample_id"]]
        assert persisted["split"] == "quarantine"
        assert persisted["label_provenance"]["labeled_by"] == "editor-2"
        assert persisted["label_provenance"]["verified_by"] is None
    finally:
        _cleanup()


def test_patch_real_changes_rotate_label_identity_but_display_and_same_values_do_not():
    store = GovernanceStore()
    client = _client(
        store,
        _actor(
            "editor-2",
            roles={"evaluation_curator"},
            scopes={"evaluation:write", "evaluation:verify"},
        ),
    )
    store.views.samples.create_real_sample(_verified_payload("real-edit"))
    try:
        original = RealSampleItem.model_validate(store.samples["real-edit"]).model_dump()
        original_provenance = original["label_provenance"]

        renamed = client.patch(
            "/evaluation/real-samples/real-edit", json={"name": "renamed"}
        )
        assert renamed.status_code == 200, renamed.text
        assert renamed.json()["label_provenance"] == original_provenance

        same_labels = client.patch(
            "/evaluation/real-samples/real-edit",
            json={"expected_rule_ids": ["R-PAYMENT", "R-PAYMENT"]},
        )
        assert same_labels.status_code == 200, same_labels.text
        assert same_labels.json()["label_provenance"] == original_provenance

        changed = client.patch(
            "/evaluation/real-samples/real-edit",
            json={"text": "甲方应在30日内付款。"},
        )
        assert changed.status_code == 200, changed.text
        body = changed.json()
        assert body["split"] == "quarantine"
        assert body["label_provenance"]["status"] == "provisional"
        assert body["label_provenance"]["labeled_by"] == "editor-2"
        assert body["label_provenance"]["verified_by"] is None
        assert (
            body["label_provenance"]["label_fingerprint"]
            != original_provenance["label_fingerprint"]
        )
    finally:
        _cleanup()


def test_real_sample_rejects_overlapping_positive_and_negative_rule_labels():
    store = GovernanceStore()
    client = _client(
        store,
        _actor(
            "editor-2",
            roles={"evaluation_curator"},
            scopes={"evaluation:write", "evaluation:verify"},
        ),
    )
    store.views.samples.create_real_sample(_verified_payload("real-overlap"))
    try:
        created = client.post(
            "/evaluation/real-samples",
            json={
                "name": "invalid-overlap",
                "text": "甲方应在90日内付款。",
                "expected_rule_ids": ["R-PAYMENT"],
                "must_not_hit": ["R-PAYMENT"],
                "source_label": "manual",
            },
        )
        assert created.status_code == 422

        patched = client.patch(
            "/evaluation/real-samples/real-overlap",
            json={"must_not_hit": ["R-PAYMENT"]},
        )
        assert patched.status_code == 400
        assert "不能同时" in patched.json()["detail"]
        assert store.samples["real-overlap"]["must_not_hit"] == []
    finally:
        _cleanup()


def test_name_only_patch_preserves_a_concurrent_verification():
    class ConcurrentVerifyStore(GovernanceStore):
        def __init__(self) -> None:
            super().__init__()
            self.verify_before_update = False
            attach_aggregate_views(self)

        def update_real_sample(self, sample_id: str, updates: dict) -> dict | None:
            if self.verify_before_update:
                self.verify_before_update = False
                current = self.samples[sample_id]
                provenance = dict(current["label_provenance"])
                provenance.update(
                    {
                        "policy": "complete",
                        "status": "verified",
                        "verified_by": "curator-2",
                        "verified_at": "2026-07-10T00:05:00+00:00",
                    }
                )
                current["split"] = "validation"
                current["label_provenance"] = provenance
            return super().update_real_sample(sample_id, updates)

    store = ConcurrentVerifyStore()
    client = _client(
        store,
        _actor(
            "maker-1",
            roles={"evaluation_curator"},
            scopes={"evaluation:write", "evaluation:verify"},
        ),
    )
    try:
        created = client.post(
            "/evaluation/real-samples",
            json={
                "name": "before",
                "text": "甲方应在90日内付款。",
                "expected_rule_ids": ["R-PAYMENT"],
            },
        ).json()
        store.verify_before_update = True
        _use_actor(
            _actor("editor-3", roles={"contract_reviewer"}, scopes={"evaluation:write"})
        )
        response = client.patch(
            f"/evaluation/real-samples/{created['sample_id']}",
            json={"name": "after"},
        )
        assert response.status_code == 200, response.text
        assert response.json()["name"] == "after"
        assert response.json()["split"] == "validation"
        assert response.json()["label_provenance"]["status"] == "verified"
        assert response.json()["label_provenance"]["verified_by"] == "curator-2"
    finally:
        _cleanup()


def test_regular_writer_cannot_mutate_or_delete_verified_gate_sample():
    store = GovernanceStore()
    store.views.samples.create_real_sample(_verified_payload("protected", split="holdout"))
    client = _client(
        store,
        _actor("writer-1", roles={"contract_reviewer"}, scopes={"evaluation:write"}),
    )
    try:
        patched = client.patch(
            "/evaluation/real-samples/protected", json={"name": "tampered"}
        )
        deleted = client.delete("/evaluation/real-samples/protected")
        assert patched.status_code == 403
        assert deleted.status_code == 403
        assert store.samples["protected"]["name"] == "protected"
    finally:
        _cleanup()


def test_holdout_is_hidden_from_regular_list_but_visible_to_curator_and_admin():
    store = GovernanceStore()
    store.views.samples.create_real_sample(_verified_payload("validation", split="validation"))
    store.views.samples.create_real_sample(_verified_payload("holdout", split="holdout"))
    client = _client(
        store,
        _actor("reviewer", roles={"contract_reviewer"}, scopes={"evaluation:read"}),
    )
    try:
        regular = client.get("/evaluation/real-samples")
        assert regular.status_code == 200, regular.text
        assert [item["sample_id"] for item in regular.json()["items"]] == ["validation"]

        _use_actor(
            _actor(
                "curator",
                roles={"evaluation_curator"},
                scopes={"evaluation:read"},
            )
        )
        curator = client.get("/evaluation/real-samples")
        assert {item["sample_id"] for item in curator.json()["items"]} == {
            "validation",
            "holdout",
        }

        _use_actor(
            _actor(
                "admin",
                roles={"system_admin"},
                scopes={"evaluation:read"},
            )
        )
        admin = client.get("/evaluation/real-samples")
        assert {item["sample_id"] for item in admin.json()["items"]} == {
            "validation",
            "holdout",
        }
    finally:
        _cleanup()


def test_real_sample_summary_excludes_holdout_details(monkeypatch):
    from app.routers import real_samples as real_samples_router

    store = GovernanceStore()
    store.views.samples.create_real_sample(_verified_payload("validation", split="validation"))
    store.views.samples.create_real_sample(_verified_payload("holdout", split="holdout"))
    captured: list[dict] = []

    def fake_summary(samples, *, trend, agent):
        captured.extend(samples)
        return {
            "cases": len(samples),
            "passed": len(samples),
            "failed": 0,
            "average_recall": 1.0 if samples else 0.0,
            "missed": 0,
            "violations": 0,
            "unexpected": 0,
            "results": [],
            "trend": trend,
        }

    monkeypatch.setattr(
        real_samples_router.evaluation, "build_summary_from_cases", fake_summary
    )
    client = _client(
        store, _actor("admin", roles={"system_admin"}, scopes={"*"})
    )
    try:
        response = client.get("/evaluation/real-samples/summary")
        assert response.status_code == 200, response.text
        assert response.json()["cases"] == 1
        assert [sample["sample_id"] for sample in captured] == ["validation"]
    finally:
        _cleanup()


def test_evaluation_dashboard_excludes_holdout_and_holdout_endpoint_is_aggregate_only():
    store = GovernanceStore()
    store.views.samples.create_real_sample(_verified_payload("validation", split="validation"))
    store.views.samples.create_real_sample(_verified_payload("holdout", split="holdout"))
    client = _client(
        store,
        _actor("reviewer", roles={"contract_reviewer"}, scopes={"evaluation:read"}),
    )
    try:
        dashboard = client.get("/evaluation/summary")
        assert dashboard.status_code == 200, dashboard.text
        assert dashboard.json()["cases"] == 1
        assert [item["file"] for item in dashboard.json()["results"]] == ["validation"]

        forbidden = client.get("/evaluation/holdout-summary")
        assert forbidden.status_code == 403

        _use_actor(
            _actor(
                "curator",
                roles={"evaluation_curator"},
                scopes={"evaluation:verify"},
            )
        )
        aggregate = client.get("/evaluation/holdout-summary")
        assert aggregate.status_code == 200, aggregate.text
        assert aggregate.json()["cases"] == 1
        assert "results" not in aggregate.json()
        assert "trend" not in aggregate.json()
    finally:
        _cleanup()


def test_feedback_conversion_records_trigger_actor(monkeypatch):
    from app.routers import feedback as feedback_router

    store = GovernanceStore()
    client = _client(
        store,
        _actor("reviewer-1", roles={"contract_reviewer"}, scopes={"evaluation:write"}),
    )
    monkeypatch.setattr(
        feedback_router,
        "_rule_improvement_item",
        lambda rule_id, store: SimpleNamespace(
            rule_id=rule_id, action="promote", title="付款周期"
        ),
    )
    monkeypatch.setattr(
        feedback_router.feedback_service,
        "feedback_evidence_for_rule",
        lambda *_args: [
            {
                "text": "甲方应在90日内付款。",
                "source_ref": "report:rpt-1/finding:f-1/clause:c-1",
            }
        ],
    )
    try:
        response = client.post(
            "/feedback/rule-improvements/R-PAYMENT/real-sample",
            json={"action": "promote"},
        )
        assert response.status_code == 200, response.text
        provenance = response.json()["label_provenance"]
        assert provenance["labeled_by"] == "reviewer-1"
        assert provenance["label_fingerprint"]
        assert store.logs[-1][0][3]["actor_id"] == "reviewer-1"
    finally:
        _cleanup()


def test_legacy_verified_payload_without_labeler_fails_closed():
    legacy = RealSampleItem.model_validate(
        {
            "sample_id": "legacy-verified",
            "name": "legacy",
            "source_label": "legacy",
            "redacted_text": "甲方应付款。",
            "expected_rule_ids": ["R-ONE"],
            "must_not_hit": [],
            "split": "validation",
            "label_provenance": {
                "policy": "complete",
                "status": "verified",
                "source": "manual",
                "derived_from_prediction": False,
                "verified_by": "curator-1",
                "verified_at": "2026-07-10T00:05:00+00:00",
            },
            "created_at": "2026-07-10T00:00:00+00:00",
        }
    )

    assert legacy.label_provenance.status == "provisional"
    assert legacy.label_provenance.labeled_by is None
    assert legacy.label_provenance.verified_by is None
    assert legacy.label_provenance.label_fingerprint == real_sample_label_fingerprint(
        legacy.redacted_text, legacy.expected_rule_ids, legacy.must_not_hit
    )
