"""Runtime rule management use cases."""
from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone
from typing import Any, cast

from app.ports.review import RuleEngineOwner
from app.ports.views import StoreWithViews

from app.services.store_access import audit
from app.auth import ActorContext
from app.config import settings
from app.contract_taxonomy import CONTRACT_TYPE_CODES, infer_contract_type
from app.models import Finding
from app.pagination import paginate_items
from app.services import dlp
from app.rule_artifacts import (
    RuleArtifactError,
    build_rule_artifact_manifest,
    canonical_sha256,
    create_rule_artifact_attestation,
    verify_rule_version_artifact,
)
from app.rule_engine import RuleEngine
from app.schemas import RuleListItem, RuleTestRequest, RuleUpdate
from app.ports.views import AggregateView
from app.ports.view_protocols import RuleStoreView
from app.services.exceptions import ConflictError, NotFoundError, ValidationError



def _rules_view(store: StoreWithViews | None) -> RuleStoreView:
    """Return the rules aggregate view, tolerating a missing store."""
    return store.views.rules if store is not None else cast(RuleStoreView, AggregateView(None, "rules"))


def list_rules(agent: RuleEngineOwner, store: StoreWithViews | None = None) -> list[RuleListItem]:
    """Return runtime rules for management UI."""
    if store is not None:
        sync_rule_state(agent, store)
    return [RuleListItem(**item) for item in agent.rule_engine.list_rules()]


def update_rule(
    rule_id: str,
    body: RuleUpdate,
    agent: RuleEngineOwner,
    store: StoreWithViews,
    *,
    actor: ActorContext | None = None,
) -> RuleListItem:
    """Update one runtime rule."""
    revision = sync_rule_state(agent, store)
    original = agent.rule_engine.snapshot()
    shadow = RuleEngine.from_snapshot(agent.rule_engine.rules_path, original)
    updates: dict[str, Any] = body.model_dump(exclude_unset=True)
    try:
        updated = shadow.update_rule(rule_id, updates)
    except re.error as exc:
        raise ValidationError(f"规则正则编译失败: {exc}") from exc
    if updated is None:
        raise NotFoundError("规则不存在")
    audited = _persist_runtime_state(
        agent,
        store,
        revision,
        shadow.snapshot(),
        audit_action="rule.update",
        audit_resource_type="rule",
        audit_resource_id=rule_id,
        audit_detail=updates,
        actor=actor,
    )
    if not hasattr(_rules_view(store), "save_rule_runtime_state"):
        agent.rule_engine.apply_snapshot(shadow.snapshot())
    if not audited:
        audit("rule.update", "rule", rule_id, updates, store=store, actor=actor)
    return RuleListItem(**updated)


def delete_rule(
    rule_id: str,
    agent: RuleEngineOwner,
    store: StoreWithViews,
    *,
    actor: ActorContext | None = None,
) -> dict[str, str]:
    """Delete one runtime rule."""
    revision = sync_rule_state(agent, store)
    original = agent.rule_engine.snapshot()
    shadow = RuleEngine.from_snapshot(agent.rule_engine.rules_path, original)
    deleted = shadow.delete_rule(rule_id)
    if deleted is None:
        raise NotFoundError("规则不存在")
    audited = _persist_runtime_state(
        agent,
        store,
        revision,
        shadow.snapshot(),
        audit_action="rule.delete",
        audit_resource_type="rule",
        audit_resource_id=rule_id,
        audit_detail=deleted,
        actor=actor,
    )
    if not hasattr(_rules_view(store), "save_rule_runtime_state"):
        agent.rule_engine.apply_snapshot(shadow.snapshot())
    if not audited:
        audit("rule.delete", "rule", rule_id, deleted, store=store, actor=actor)
    return {"status": "deleted", "rule_id": rule_id}


def save_rule_version(
    message: str,
    agent: RuleEngineOwner,
    store: StoreWithViews,
    *,
    actor: ActorContext | None = None,
) -> dict:
    """Persist the current runtime rules as a rollback version."""
    if hasattr(_rules_view(store), "save_rule_version_and_activate"):
        revision = sync_rule_state(agent, store)
        return persist_current_rule_version(message, agent, store, revision, actor=actor)
    version = agent.rule_engine.save_version(message)
    audit(
        "rule.version.save",
        "rule_version",
        version["version_id"],
        version,
        store=store,
        actor=actor,
    )
    return version


def list_rule_versions(
    agent: RuleEngineOwner,
    store: StoreWithViews | None = None,
    *,
    limit: int | None = None,
    offset: int = 0,
) -> list[dict]:
    if store is not None and hasattr(_rules_view(store), "list_rule_version_records"):
        try:
            return _rules_view(store).list_rule_version_records(limit=limit, offset=offset)
        except TypeError:
            versions = _rules_view(store).list_rule_version_records()
    else:
        versions = agent.rule_engine.list_versions()
    if limit is None:
        return versions
    return versions[max(0, offset):max(0, offset) + max(1, limit)]


def list_rule_versions_page(
    agent: RuleEngineOwner,
    store: StoreWithViews | None = None,
    *,
    limit: int,
    cursor: str | None = None,
) -> dict[str, Any]:
    if store is not None and hasattr(_rules_view(store), "list_rule_version_records_page"):
        return _rules_view(store).list_rule_version_records_page(limit=limit, cursor=cursor)
    if store is not None and hasattr(_rules_view(store), "list_rule_version_records"):
        versions = _rules_view(store).list_rule_version_records()
    else:
        versions = agent.rule_engine.list_versions()
    return paginate_items(
        versions,
        limit=limit,
        cursor=cursor,
        id_key="version_id",
        descending=True,
    )


def latest_rule_version_diff(agent: RuleEngineOwner, store: StoreWithViews | None = None) -> dict:
    if store is not None and hasattr(_rules_view(store), "list_rule_version_records"):
        try:
            versions = _rules_view(store).list_rule_version_records(limit=2, offset=0)
        except TypeError:
            versions = _rules_view(store).list_rule_version_records()[:2]
        return _latest_shared_version_diff(versions)
    return agent.rule_engine.latest_version_diff()


def delete_rule_version(
    version_id: str,
    agent: RuleEngineOwner,
    store: StoreWithViews,
    *,
    actor: ActorContext | None = None,
) -> dict[str, str]:
    if hasattr(_rules_view(store), "get_rule_version_record"):
        existing = _rules_view(store).get_rule_version_record(version_id)
        if existing is None:
            raise NotFoundError("规则版本不存在")
        state = _rules_view(store).get_rule_runtime_state()
        if state and state.get("active_version_id") == version_id:
            raise ConflictError("当前激活规则版本不能删除")
        atomic = getattr(_rules_view(store), "delete_rule_version_record_with_audit", None)
        if callable(atomic):
            deleted_ok = atomic(
                version_id,
                audit_action="rule.version.delete",
                audit_resource_type="rule_version",
                audit_resource_id=version_id,
                audit_detail=_governance_audit_detail(existing, actor),
                actor_id=actor.actor_id if actor else None,
                credential_id=actor.credential_id if actor else None,
            )
        else:
            deleted_ok = _rules_view(store).delete_rule_version_record(version_id)
        if not deleted_ok:
            raise ConflictError("规则版本删除冲突")
        if not callable(atomic):
            audit(
                "rule.version.delete",
                "rule_version",
                version_id,
                existing,
                store=store,
                actor=actor,
            )
        return {"status": "deleted", "version_id": version_id}
    deleted = agent.rule_engine.delete_version(version_id)
    if deleted is None:
        raise NotFoundError("规则版本不存在")
    audit(
        "rule.version.delete",
        "rule_version",
        version_id,
        deleted,
        store=store,
        actor=actor,
    )
    return {"status": "deleted", "version_id": version_id}


def rollback_rule_version(
    version_id: str,
    agent: RuleEngineOwner,
    store: StoreWithViews,
    *,
    actor: ActorContext | None = None,
) -> dict:
    if hasattr(_rules_view(store), "get_rule_version_record"):
        version = _rules_view(store).get_rule_version_record(version_id)
        if version is None:
            raise NotFoundError("规则版本不存在")
        revision = sync_rule_state(agent, store)
        snapshot = version.get("snapshot") or {}
        result: dict[str, Any] = {
            "version_id": version_id,
            "rule_count": len(snapshot.get("rules", [])),
            "message": "已回滚到指定规则版本",
        }
        atomic = getattr(_rules_view(store), "rollback_rule_runtime_with_audit", None)
        if callable(atomic):
            saved = atomic(
                version_id,
                expected_revision=revision,
                audit_action="rule.version.rollback",
                audit_resource_type="rule_version",
                audit_resource_id=version_id,
                audit_detail=_governance_audit_detail(result, actor),
                actor_id=actor.actor_id if actor else None,
                credential_id=actor.credential_id if actor else None,
            )
        else:
            saved = _rules_view(store).save_rule_runtime_state(
                snapshot,
                expected_revision=revision,
                active_version_id=version_id,
            )
        if saved is None:
            sync_rule_state(agent, store, force=True)
            raise ConflictError("规则状态已被其他操作更新，请重试")
        if callable(atomic):
            snapshot = dict(saved.get("snapshot") or {})
        sync_rule_state(agent, store, force=True)
        if not callable(atomic):
            audit(
                "rule.version.rollback",
                "rule_version",
                version_id,
                result,
                store=store,
                actor=actor,
            )
        return result
    local_result = agent.rule_engine.rollback_version(version_id)
    if local_result is None:
        raise NotFoundError("规则版本不存在")
    audit(
        "rule.version.rollback",
        "rule_version",
        version_id,
        local_result,
        store=store,
        actor=actor,
    )
    return local_result


def test_rules(body: RuleTestRequest, agent: RuleEngineOwner, store: StoreWithViews) -> list[Finding]:
    """Run the current rule configuration against ad hoc text."""
    sync_rule_state(agent, store)
    if not body.text.strip():
        raise ValidationError("测试文本为空")
    contract_type = body.contract_type or ""
    if contract_type in ("", "auto"):
        contract_type, _ = infer_contract_type("测试文本", body.text)
    elif contract_type == "all":
        contract_type = "general_commercial"
    elif contract_type not in CONTRACT_TYPE_CODES:
        raise ValidationError("未知合同类型")
    findings = agent.rule_engine.test_text(
        body.text,
        contract_type=contract_type,
        review_perspective=body.review_perspective,
    )
    audit(
        "rule.test",
        "rule",
        "runtime",
        {
            "text_length": len(body.text),
            "contract_type": contract_type,
            "review_perspective": body.review_perspective.value,
            "findings": len(findings),
        },
        store=store,
    )
    return findings


def sync_rule_state(
    agent: RuleEngineOwner,
    store: StoreWithViews,
    *,
    force: bool = False,
    allow_initialize: bool = True,
) -> int:
    if not hasattr(_rules_view(store), "get_rule_runtime_state"):
        return 0
    engine_revision = getattr(agent.rule_engine, "_shared_revision", None)
    if not force and engine_revision is not None:
        # 热路径短路:revision 未变化时跳过全量快照拉取与 Ed25519 验签。
        # 每次 /review、每个任务、/health 都会走到这里;规则库不变时
        # 全量同步是纯浪费(两次大 JSONB 读 + 一次验签)。
        peek = getattr(_rules_view(store), "get_rule_runtime_revision", None)
        if callable(peek):
            current = peek()
            if current is not None and int(current) == int(engine_revision):
                return int(current)
    state = _rules_view(store).get_rule_runtime_state()
    if state is None:
        if settings.is_production:
            raise ConflictError("生产规则 runtime 尚未初始化签名基线")
        if not allow_initialize:
            # 只读调用(如 /health)不因状态未初始化而写库;按本地引擎回答
            return int(engine_revision or 0)
        snapshot = agent.rule_engine.snapshot()
        saved = _rules_view(store).save_rule_runtime_state(snapshot, expected_revision=0)
        state = saved or _rules_view(store).get_rule_runtime_state()
    if state is None:
        raise ConflictError("规则共享状态初始化失败")
    revision = int(state["revision"])
    snapshot = {
        key: value
        for key, value in state.items()
        if key not in {"revision", "active_version_id"}
    }
    active_version_id = state.get("active_version_id")
    if active_version_id is None:
        if settings.is_production:
            raise ConflictError("生产环境拒绝 legacy 规则 runtime，请初始化签名基线")
        snapshot_sha256 = canonical_sha256(snapshot)
        artifact_identity = {
            "status": "legacy",
            "key_id": None,
            "manifest_sha256": snapshot_sha256,
            "snapshot_sha256": snapshot_sha256,
            "version_id": str(snapshot.get("version") or ""),
        }
    else:
        if not hasattr(_rules_view(store), "get_rule_version_record"):
            raise ConflictError("激活规则版本无法读取，拒绝应用未验证 runtime")
        version = _rules_view(store).get_rule_version_record(str(active_version_id))
        if version is None:
            raise ConflictError("激活规则版本不存在，拒绝应用 runtime")
        try:
            artifact_identity = verify_rule_version_artifact(version, snapshot)
        except RuleArtifactError as exc:
            raise ConflictError(f"激活规则 artifact 验证失败: {exc}") from exc
    if force or getattr(agent.rule_engine, "_shared_revision", None) != revision:
        applied = agent.rule_engine.apply_snapshot(
            snapshot,
            revision=revision,
            artifact_identity=artifact_identity,
        )
        if applied is False:
            current = agent.rule_engine.capture_execution_snapshot()
            return int(current.revision if current.revision is not None else revision)
    else:
        bound = agent.rule_engine.bind_execution_identity(revision, artifact_identity)
        if bound is False:
            current = agent.rule_engine.capture_execution_snapshot()
            return int(current.revision if current.revision is not None else revision)
    return revision


def active_rule_artifact_identity(agent: RuleEngineOwner) -> dict[str, Any]:
    rule_engine = getattr(agent, "rule_engine", None)
    if rule_engine is None:
        return {}
    identity = getattr(rule_engine, "_shared_artifact_identity", None)
    return dict(identity) if isinstance(identity, dict) else {}


def persist_current_rule_version(
    message: str,
    agent: RuleEngineOwner,
    store: StoreWithViews,
    expected_revision: int,
    *,
    actor: ActorContext | None = None,
) -> dict:
    state = _rules_view(store).get_rule_runtime_state() if hasattr(_rules_view(store), "get_rule_runtime_state") else None
    try:
        version, snapshot = build_rule_version(
            message,
            agent,
            base_revision=expected_revision,
            parent_version_id=state.get("active_version_id") if state else None,
        )
    except RuleArtifactError as exc:
        raise ConflictError(f"规则 artifact 签名失败: {exc}") from exc
    version_id = version["version_id"]
    atomic = getattr(_rules_view(store), "save_rule_version_and_activate_with_audit", None)
    if callable(atomic):
        saved = atomic(
            version,
            snapshot,
            expected_revision=expected_revision,
            audit_action="rule.version.save",
            audit_resource_type="rule_version",
            audit_resource_id=version_id,
            audit_detail=_governance_audit_detail(version, actor),
            actor_id=actor.actor_id if actor else None,
            credential_id=actor.credential_id if actor else None,
        )
    else:
        saved = _rules_view(store).save_rule_version_and_activate(
            version,
            snapshot,
            expected_revision=expected_revision,
        )
    if saved is None:
        sync_rule_state(agent, store, force=True)
        raise ConflictError("规则状态已被其他操作更新，请重试")
    sync_rule_state(agent, store, force=True)
    if not callable(atomic):
        audit(
            "rule.version.save",
            "rule_version",
            version_id,
            version,
            store=store,
            actor=actor,
        )
    return version


def build_rule_version(
    message: str,
    agent: RuleEngineOwner,
    *,
    base_revision: int,
    parent_version_id: str | None,
) -> tuple[dict, dict]:
    version_id = datetime.now(timezone.utc).strftime("rules-%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
    snapshot = agent.rule_engine.snapshot()
    snapshot["version"] = version_id
    manifest = build_rule_artifact_manifest(
        snapshot=snapshot,
        version_id=version_id,
        parent_version_id=parent_version_id,
        base_revision=base_revision,
        iteration_id=None,
        evaluation_artifact_sha256=None,
    )
    version = {
        "version_id": version_id,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "message": message or "保存运行时规则配置",
        "rule_count": len(snapshot["rules"]),
        "snapshot": snapshot,
        "parent_version_id": parent_version_id,
        "base_revision": base_revision,
        "iteration_id": None,
        "evaluation_artifact_sha256": None,
        "artifact_attestation": create_rule_artifact_attestation(manifest),
    }
    return version, snapshot


def _persist_runtime_state(
    agent: RuleEngineOwner,
    store: StoreWithViews,
    expected_revision: int,
    candidate_snapshot: dict,
    *,
    audit_action: str,
    audit_resource_type: str,
    audit_resource_id: str,
    audit_detail: dict[str, Any],
    actor: ActorContext | None,
) -> bool:
    if not hasattr(_rules_view(store), "save_rule_runtime_state"):
        return False
    atomic = getattr(_rules_view(store), "save_rule_runtime_state_with_audit", None)
    try:
        if callable(atomic):
            saved = atomic(
                candidate_snapshot,
                expected_revision=expected_revision,
                audit_action=audit_action,
                audit_resource_type=audit_resource_type,
                audit_resource_id=audit_resource_id,
                audit_detail=_governance_audit_detail(audit_detail, actor),
                actor_id=actor.actor_id if actor else None,
                credential_id=actor.credential_id if actor else None,
            )
        else:
            saved = _rules_view(store).save_rule_runtime_state(
                candidate_snapshot,
                expected_revision=expected_revision,
            )
    except Exception:
        sync_rule_state(agent, store, force=True)
        raise
    if saved is None:
        sync_rule_state(agent, store, force=True)
        raise ConflictError("规则状态已被其他操作更新，请重试")
    sync_rule_state(agent, store, force=True)
    return callable(atomic)


def _governance_audit_detail(
    detail: dict[str, Any],
    actor: ActorContext | None,
) -> dict[str, Any]:
    payload = dict(detail)
    if actor is not None:
        payload.update(
            {
                "actor_id": actor.actor_id,
                "actor_roles": sorted(actor.roles),
                "actor_scopes": sorted(actor.scopes),
                "actor_auth_method": actor.auth_method,
                "tenant_id": actor.tenant_id,
                "credential_id": actor.credential_id,
            }
        )
    return dlp.redact_data(payload)


def _latest_shared_version_diff(versions: list[dict]) -> dict:
    if len(versions) < 2:
        return {
            "base_version_id": None,
            "target_version_id": versions[0]["version_id"] if versions else None,
            "added": [],
            "removed": [],
            "modified": [],
            "summary": {"added": 0, "removed": 0, "modified": 0},
        }
    target, base = versions[0], versions[1]
    target_rules = {
        str(rule.get("id")): rule for rule in target.get("snapshot", {}).get("rules", [])
    }
    base_rules = {
        str(rule.get("id")): rule for rule in base.get("snapshot", {}).get("rules", [])
    }
    added = sorted(set(target_rules) - set(base_rules))
    removed = sorted(set(base_rules) - set(target_rules))
    modified = sorted(
        rule_id
        for rule_id in set(target_rules) & set(base_rules)
        if target_rules[rule_id] != base_rules[rule_id]
    )
    return {
        "base_version_id": base["version_id"],
        "target_version_id": target["version_id"],
        "added": [{"rule_id": item} for item in added],
        "removed": [{"rule_id": item} for item in removed],
        "modified": [{"rule_id": item, "fields": []} for item in modified],
        "summary": {"added": len(added), "removed": len(removed), "modified": len(modified)},
    }
