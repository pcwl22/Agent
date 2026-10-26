"""SDD/TDD contracts for real-sample split and label provenance."""
from __future__ import annotations

from app.ports.views import attach_aggregate_views

from datetime import datetime, timezone
from types import SimpleNamespace

from fastapi.testclient import TestClient

from app import api, dependencies
from app.auth import ActorContext, get_actor_context
from app.schemas import RealSampleItem
from app.services.real_sample_labels import real_sample_label_fingerprint


class ProvenanceStore:
    def __init__(self) -> None:
        self.samples: dict[str, dict] = {}
        self.logs = []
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
        current_fingerprint = (current.get("label_provenance") or {}).get(
            "label_fingerprint"
        )
        if current_fingerprint != expected_label_fingerprint:
            return None
        current.update(updates)
        return dict(current)

    def add_audit(self, *args, **kwargs):
        self.logs.append((args, kwargs))


def _actor(actor_id: str, *, roles: set[str], scopes: set[str]) -> ActorContext:
    return ActorContext(
        actor_id=actor_id,
        tenant_id="default",
        credential_id=f"credential-{actor_id}",
        roles=frozenset(roles),
        scopes=frozenset(scopes),
        auth_method="test",
    )


def _client(store: ProvenanceStore, actor: ActorContext) -> TestClient:
    dependencies.set_store_override(store)
    api.app.dependency_overrides[get_actor_context] = lambda: actor
    return TestClient(api.app)


def _cleanup() -> None:
    api.app.dependency_overrides.pop(get_actor_context, None)
    dependencies.reset_overrides()


def test_legacy_real_sample_defaults_to_fail_closed_provenance():
    labeled = RealSampleItem.model_validate(
        {
            "sample_id": "legacy-labeled",
            "name": "legacy",
            "source_label": "legacy",
            "redacted_text": "甲方应付款。",
            "expected_rule_ids": ["R-ONE"],
            "must_not_hit": [],
            "created_at": "2026-07-10T00:00:00+00:00",
        }
    )
    unlabeled = RealSampleItem.model_validate(
        {
            "sample_id": "legacy-unlabeled",
            "name": "legacy",
            "source_label": "legacy",
            "redacted_text": "甲方应付款。",
            "created_at": "2026-07-10T00:00:00+00:00",
        }
    )

    assert labeled.split == "quarantine"
    assert labeled.label_provenance.policy == "partial"
    assert labeled.label_provenance.status == "provisional"
    assert labeled.label_provenance.source == "legacy_unknown"
    assert labeled.label_provenance.derived_from_prediction is None
    assert unlabeled.label_provenance.policy == "unlabeled"
    assert unlabeled.label_provenance.status == "unlabeled"


def test_manual_create_is_server_owned_quarantine_and_rejects_forged_provenance():
    store = ProvenanceStore()
    client = _client(
        store,
        _actor("reviewer", roles={"contract_reviewer"}, scopes={"evaluation:write"}),
    )
    try:
        forged = client.post(
            "/evaluation/real-samples",
            json={
                "name": "forged",
                "text": "甲方应付款。",
                "split": "holdout",
                "label_provenance": {"status": "verified"},
            },
        )
        assert forged.status_code == 422

        response = client.post(
            "/evaluation/real-samples",
            json={
                "name": "manual",
                "text": "甲方应在90日内付款。",
                "expected_rule_ids": ["R-PAYMENT"],
            },
        )
        assert response.status_code == 200, response.text
        sample = response.json()
        assert sample["split"] == "quarantine"
        provenance = sample["label_provenance"]
        assert provenance == {
            "policy": "partial",
            "status": "provisional",
            "source": "manual",
            "derived_from_prediction": False,
            "label_fingerprint": provenance["label_fingerprint"],
            "labeled_by": "reviewer",
            "labeled_at": provenance["labeled_at"],
            "verified_by": None,
            "verified_at": None,
        }
        assert provenance["label_fingerprint"] == real_sample_label_fingerprint(
            sample["redacted_text"], sample["expected_rule_ids"], sample["must_not_hit"]
        )
        assert sample["example_fingerprints"]
        assert sample["source_refs"] == []
    finally:
        _cleanup()


def test_feedback_conversion_is_prediction_derived_train_data(monkeypatch):
    from app.routers import feedback as feedback_router

    store = ProvenanceStore()
    client = _client(
        store,
        _actor("reviewer", roles={"contract_reviewer"}, scopes={"evaluation:write"}),
    )
    monkeypatch.setattr(
        feedback_router,
        "_rule_improvement_item",
        lambda rule_id, store: SimpleNamespace(
            rule_id=rule_id,
            action="promote",
            title="付款周期",
        ),
    )
    monkeypatch.setattr(
        feedback_router.feedback_service,
        "feedback_evidence_for_rule",
        lambda *_args: [
            {
                "text": "联系人13812345678，甲方应在90日内付款。",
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
        sample = response.json()
        assert sample["split"] == "train"
        assert sample["label_provenance"]["policy"] == "partial"
        assert sample["label_provenance"]["status"] == "provisional"
        assert sample["label_provenance"]["source"] == "feedback"
        assert sample["label_provenance"]["derived_from_prediction"] is True
        assert sample["source_refs"] == ["report:rpt-1/finding:f-1/clause:c-1"]
        assert sample["example_fingerprints"]
    finally:
        _cleanup()


def test_verify_requires_role_and_scope_and_records_authenticated_actor():
    store = ProvenanceStore()
    labeled_at = datetime.now(timezone.utc).isoformat()
    label_fingerprint = real_sample_label_fingerprint(
        "甲方应付款。", ["R-ONE"], []
    )
    sample = RealSampleItem(
        sample_id="real-verify",
        name="verify",
        source_label="manual",
        redacted_text="甲方应付款。",
        expected_rule_ids=["R-ONE"],
        created_at=datetime.now(timezone.utc).isoformat(),
        split="quarantine",
        label_provenance={
            "policy": "partial",
            "status": "provisional",
            "source": "manual",
            "derived_from_prediction": False,
            "label_fingerprint": label_fingerprint,
            "labeled_by": "maker-1",
            "labeled_at": labeled_at,
        },
    )
    store.views.samples.create_real_sample(sample.model_dump())
    try:
        role_only = _client(
            store,
            _actor("role-only", roles={"evaluation_curator"}, scopes=set()),
        )
        assert role_only.post(
            "/evaluation/real-samples/real-verify/verify", json={"split": "validation"}
        ).status_code == 403

        scope_only = _client(
            store,
            _actor("scope-only", roles={"contract_reviewer"}, scopes={"evaluation:verify"}),
        )
        assert scope_only.post(
            "/evaluation/real-samples/real-verify/verify", json={"split": "validation"}
        ).status_code == 403

        authorized = _client(
            store,
            _actor(
                "curator-1",
                roles={"evaluation_curator"},
                scopes={"evaluation:verify"},
            ),
        )
        response = authorized.post(
            "/evaluation/real-samples/real-verify/verify",
            json={
                "split": "validation",
                "expected_label_fingerprint": label_fingerprint,
            },
        )
        assert response.status_code == 200, response.text
        verified = response.json()
        assert verified["split"] == "validation"
        assert verified["label_provenance"]["policy"] == "complete"
        assert verified["label_provenance"]["status"] == "verified"
        assert verified["label_provenance"]["verified_by"] == "curator-1"
        assert verified["label_provenance"]["verified_at"]
    finally:
        _cleanup()


def test_prediction_derived_sample_cannot_be_verified_and_patch_invalidates_verification():
    store = ProvenanceStore()
    feedback = RealSampleItem(
        sample_id="real-feedback",
        name="feedback",
        source_label="feedback:promote",
        redacted_text="甲方应付款。",
        expected_rule_ids=["R-ONE"],
        created_at=datetime.now(timezone.utc).isoformat(),
        split="train",
        label_provenance={
            "policy": "partial",
            "status": "provisional",
            "source": "feedback",
            "derived_from_prediction": True,
        },
    )
    store.views.samples.create_real_sample(feedback.model_dump())
    curator = _client(
        store,
        _actor(
            "curator",
            roles={"evaluation_curator"},
            scopes={"evaluation:verify", "evaluation:write"},
        ),
    )
    try:
        blocked = curator.post(
            "/evaluation/real-samples/real-feedback/verify",
            json={
                "split": "holdout",
                "expected_label_fingerprint": feedback.label_provenance.label_fingerprint,
            },
        )
        assert blocked.status_code == 409

        manual = RealSampleItem(
            sample_id="real-edit",
            name="manual",
            source_label="manual",
            redacted_text="甲方应付款。",
            expected_rule_ids=["R-ONE"],
            created_at=datetime.now(timezone.utc).isoformat(),
            split="validation",
            label_provenance={
                "policy": "complete",
                "status": "verified",
                "source": "manual",
                "derived_from_prediction": False,
                "label_fingerprint": real_sample_label_fingerprint(
                    "甲方应付款。", ["R-ONE"], []
                ),
                "labeled_by": "maker-1",
                "labeled_at": datetime.now(timezone.utc).isoformat(),
                "verified_by": "curator",
                "verified_at": datetime.now(timezone.utc).isoformat(),
            },
        )
        store.views.samples.create_real_sample(manual.model_dump())
        renamed = curator.patch(
            "/evaluation/real-samples/real-edit", json={"name": "renamed"}
        )
        assert renamed.status_code == 200
        assert renamed.json()["label_provenance"]["status"] == "verified"

        changed = curator.patch(
            "/evaluation/real-samples/real-edit",
            json={"expected_rule_ids": ["R-TWO"]},
        )
        assert changed.status_code == 200
        assert changed.json()["split"] == "quarantine"
        assert changed.json()["label_provenance"]["status"] == "provisional"
        assert changed.json()["label_provenance"]["policy"] == "partial"
        assert changed.json()["label_provenance"]["source"] == "manual"
        assert changed.json()["label_provenance"]["derived_from_prediction"] is False
        assert changed.json()["label_provenance"]["verified_by"] is None
        assert changed.json()["label_provenance"]["verified_at"] is None
    finally:
        _cleanup()


def test_evaluation_summary_uses_only_verified_validation_samples():
    store = ProvenanceStore()
    client = _client(
        store,
        _actor(
            "maker",
            roles={"contract_reviewer"},
            scopes={"evaluation:read", "evaluation:write"},
        ),
    )
    try:
        created = client.post(
            "/evaluation/real-samples",
            json={
                "name": "gate-sample",
                "text": "甲方应在收到发票后90日内付款。",
                "expected_rule_ids": ["R-PATTERN-PAYMENT-CYCLE"],
            },
        )
        assert created.status_code == 200, created.text
        before = client.get("/evaluation/real-samples/summary")
        assert before.status_code == 200
        assert before.json()["cases"] == 0

        curator = _client(
            store,
            _actor(
                "curator",
                roles={"evaluation_curator"},
                scopes={"evaluation:read", "evaluation:verify"},
            ),
        )
        verified = curator.post(
            f"/evaluation/real-samples/{created.json()['sample_id']}/verify",
            json={
                "split": "validation",
                "expected_label_fingerprint": created.json()["label_provenance"][
                    "label_fingerprint"
                ],
            },
        )
        assert verified.status_code == 200, verified.text
        after = curator.get("/evaluation/real-samples/summary")
        assert after.status_code == 200
        assert after.json()["cases"] == 1
    finally:
        _cleanup()
