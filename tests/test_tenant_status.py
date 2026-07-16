from __future__ import annotations

from app.auth import ActorContext
from app.routers import system


class _RuleEngine:
    def list_rules(self):
        return [{"id": "R-1", "enabled": True}, {"id": "R-2", "enabled": False}]


class _Agent:
    rule_engine = _RuleEngine()


def test_tenant_status_uses_authenticated_tenant_policy(monkeypatch):
    actor = ActorContext(
        actor_id="reviewer",
        roles=frozenset({"contract_reviewer"}),
        scopes=frozenset({"contract:review"}),
        auth_method="test",
        tenant_id="tenant-a",
    )
    monkeypatch.setattr(system.rule_service, "sync_rule_state", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(system.settings, "deepseek_api_key", "configured")
    monkeypatch.setattr(
        type(system.settings),
        "llm_policy_for_tenant",
        lambda _self, tenant_id: "allow_raw" if tenant_id == "tenant-a" else "deny",
    )

    response = system.tenant_status(
        actor=actor,
        store=object(),
        agent=_Agent(),
    )

    assert response.status == "ok"
    assert response.rule_count == 2
    assert response.llm_enabled is True
