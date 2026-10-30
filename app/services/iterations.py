"""Governed autonomous rule-iteration orchestration.

The contract-review core in ``app.agent`` is intentionally treated as a black
box. Candidate evaluation uses isolated RuleEngine snapshots and promotion is
performed by the PostgreSQL control plane.
"""
from __future__ import annotations

import hashlib
import json
import math
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any

from app.ports.review import RuleEngineOwner
from app.ports.views import StoreWithViews

from app import evaluation
from app.auth import ActorContext
from app.config import settings
from app.ports.views import view_for
from app.rule_engine import RuleEngine
from app.schemas import RuleCandidateItem
from app.services import feedback as feedback_service
from app.services import canary as canary_service
from app.services import dlp
from app.services import rules as rule_service
from app.services.real_sample_labels import real_sample_label_fingerprint
from app.rule_artifacts import (
    RuleArtifactError,
    build_rule_artifact_manifest,
    canonical_sha256,
    create_rule_artifact_attestation,
)

class IterationError(RuntimeError):
    pass


DEPLOYABLE_CANDIDATE_ACTIONS = frozenset({"narrow", "promote"})


DEFAULT_POLICY: dict[str, float | int] = {
    "min_cases": 40,
    "max_recall_drop": 0.0,
    "max_failed_increase": 0,
    "max_missed_increase": 0,
    "max_violations_increase": 0,
    "max_unexpected_increase": 0,
}

_POLICY_KEYS = frozenset(DEFAULT_POLICY)
_COUNT_POLICY_KEYS = frozenset(
    {
        "max_failed_increase",
        "max_missed_increase",
        "max_violations_increase",
        "max_unexpected_increase",
    }
)


def validate_quality_policy(policy: dict[str, Any] | None) -> dict[str, float | int]:
    """Return a bounded policy that is never weaker than DEFAULT_POLICY."""
    supplied = dict(policy or {})
    unknown = set(supplied) - _POLICY_KEYS
    if unknown:
        raise IterationError("质量策略包含未知字段: " + ", ".join(sorted(unknown)))

    active: dict[str, float | int] = dict(DEFAULT_POLICY)
    active.update(supplied)
    min_cases = active["min_cases"]
    if isinstance(min_cases, bool) or not isinstance(min_cases, int):
        raise IterationError("质量策略 min_cases 必须是整数")
    if min_cases < int(DEFAULT_POLICY["min_cases"]):
        raise IterationError("客户端质量策略不得弱化 DEFAULT_POLICY.min_cases")
    if min_cases > 1_000_000:
        raise IterationError("质量策略 min_cases 越界")

    recall_drop = active["max_recall_drop"]
    if isinstance(recall_drop, bool) or not isinstance(recall_drop, (int, float)):
        raise IterationError("质量策略 max_recall_drop 必须是数值")
    recall_drop = float(recall_drop)
    if recall_drop > float(DEFAULT_POLICY["max_recall_drop"]):
        raise IterationError("客户端质量策略不得弱化 DEFAULT_POLICY.max_recall_drop")
    if not math.isfinite(recall_drop) or recall_drop < -1.0:
        raise IterationError("质量策略 max_recall_drop 越界")
    active["max_recall_drop"] = recall_drop

    for name in _COUNT_POLICY_KEYS:
        value = active[name]
        if isinstance(value, bool) or not isinstance(value, int):
            raise IterationError(f"质量策略 {name} 必须是整数")
        if value > int(DEFAULT_POLICY[name]):
            raise IterationError(f"客户端质量策略不得弱化 DEFAULT_POLICY.{name}")
        if value < -1_000_000:
            raise IterationError(f"质量策略 {name} 越界")
    return active


def evaluate_quality_gates(
    baseline: dict[str, Any],
    candidate: dict[str, Any],
    policy: dict[str, Any] | None = None,
) -> dict[str, Any]:
    active = validate_quality_policy(policy)
    recall_drop = float(baseline.get("average_recall", 0.0)) - float(
        candidate.get("average_recall", 0.0)
    )
    comparisons = (
        (
            "minimum_cases",
            int(candidate.get("cases", 0)),
            int(active["min_cases"]),
            int(candidate.get("cases", 0)) >= int(active["min_cases"]),
        ),
        (
            "average_recall_drop",
            recall_drop,
            float(active["max_recall_drop"]),
            recall_drop <= float(active["max_recall_drop"]),
        ),
        *_increase_gates(baseline, candidate, active),
    )
    gates = [
        {
            "name": name,
            "observed": observed,
            "threshold": threshold,
            "passed": passed,
        }
        for name, observed, threshold, passed in comparisons
    ]
    return {
        "passed": all(gate["passed"] for gate in gates),
        "policy": active,
        "gates": gates,
    }


def _increase_gates(
    baseline: dict[str, Any],
    candidate: dict[str, Any],
    policy: dict[str, Any],
) -> tuple[tuple[str, int, int, bool], ...]:
    names = ("failed", "missed", "violations", "unexpected")
    out = []
    for name in names:
        increase = int(candidate.get(name, 0)) - int(baseline.get(name, 0))
        threshold = int(policy[f"max_{name}_increase"])
        out.append((f"{name}_increase", increase, threshold, increase <= threshold))
    return tuple(out)


def run_autonomous_cycle(
    *,
    mode: str,
    max_candidates: int,
    policy: dict[str, Any] | None,
    agent: RuleEngineOwner,
    store: StoreWithViews,
    proposer_actor: str = "autonomous-generator",
) -> dict[str, Any]:
    _require_autonomous_store(store)
    if mode not in {"shadow", "auto"}:
        raise IterationError("自主循环只支持 shadow 或 auto 模式")
    if mode == "auto" and not settings.iteration_auto_promote_enabled:
        raise IterationError("自主迭代 auto 模式未启用")
    if not 1 <= max_candidates <= 20:
        raise IterationError("单次自主循环候选数量必须在 1 到 20 之间")
    active_policy = validate_quality_policy(policy)

    candidates = store.views.rules.list_rule_candidates("all")
    by_fingerprint = {
        str(item.get("fingerprint")): item
        for item in candidates
        if item.get("fingerprint") and str(item.get("status")) == "open"
    }
    terminal_fingerprints = {
        str(item.get("fingerprint"))
        for item in candidates
        if item.get("fingerprint") and str(item.get("status")) != "open"
    }
    runs_by_candidate: dict[str, dict[str, Any]] = {}
    for item in store.views.iterations.list_iteration_runs(limit=500):
        candidate_id = str(item.get("candidate_id") or "")
        if candidate_id:
            # list_iteration_runs is newest-first; preserve the first run.
            runs_by_candidate.setdefault(candidate_id, item)
    result: dict[str, Any] = {
        "mode": mode,
        "created": 0,
        "reused": 0,
        "skipped": 0,
        "candidates": [],
        "iterations": [],
    }
    handled_fingerprints: set[str] = set()

    for improvement in feedback_service.rule_improvements(store):
        if improvement.priority != "high" or improvement.action not in {"narrow", "promote"}:
            result["skipped"] += 1
            continue
        examples = feedback_service.feedback_examples_for_rule(
            improvement.rule_id,
            improvement.action,
            store,
        )
        protected = dlp.protect_examples(examples)
        if not protected.examples:
            result["skipped"] += 1
            continue
        fingerprint = _candidate_fingerprint(
            improvement.rule_id,
            improvement.action,
            improvement.recommendation,
            protected.examples,
        )
        if fingerprint in terminal_fingerprints:
            result["skipped"] += 1
            continue
        existing = by_fingerprint.get(fingerprint)
        if existing is not None:
            result["reused"] += 1
            candidate = existing
        else:
            if len(handled_fingerprints) >= max_candidates:
                break
            candidate = {
                "candidate_id": f"cand-auto-{fingerprint[:12]}",
                "rule_id": improvement.rule_id,
                "title": dlp.redact_text(improvement.title),
                "action": improvement.action,
                "priority": improvement.priority,
                "recommendation": dlp.redact_text(improvement.recommendation),
                "examples": protected.examples,
                "example_fingerprints": protected.fingerprints,
                "source_refs": protected.source_refs,
                "status": "open",
                "source": "autonomous",
                "fingerprint": fingerprint,
                "created_by": proposer_actor,
                "created_at": datetime.now(timezone.utc).isoformat(),
            }
            store.views.rules.create_rule_candidate(candidate)
            by_fingerprint[fingerprint] = candidate
            result["created"] += 1
        if fingerprint in handled_fingerprints:
            continue
        handled_fingerprints.add(fingerprint)
        result["candidates"].append(candidate)

        candidate_id = str(candidate["candidate_id"])
        run = runs_by_candidate.get(candidate_id)
        if run is None:
            run = start_iteration(
                candidate_id,
                mode=mode,
                policy=active_policy,
                proposer_actor=proposer_actor,
                agent=agent,
                store=store,
            )
            runs_by_candidate[candidate_id] = run
        result["iterations"].append(public_iteration(run))
    return result


def _build_isolated_evaluation_dataset(
    candidate: RuleCandidateItem,
    real_samples: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Build a gate corpus that excludes candidate evidence and unproven samples."""
    candidate_fingerprints = _valid_fingerprints(candidate.example_fingerprints)
    candidate_fingerprints.update(
        dlp.fingerprint_text(example)
        for example in candidate.examples
        if isinstance(example, str) and example.strip()
    )
    candidate_source_refs = _normalized_source_refs(candidate.source_refs)

    included_real: list[dict[str, Any]] = []
    included_real_identities: list[dict[str, Any]] = []
    real_inventory: list[dict[str, Any]] = []
    excluded_by_reason: dict[str, int] = {}
    for raw_sample in real_samples:
        sample = dict(raw_sample)
        declared_fingerprints = _valid_fingerprints(
            sample.get("example_fingerprints")
            or sample.get("content_fingerprints")
            or sample.get("fingerprints")
            or []
        )
        fragment_fingerprints, content_fingerprints = _sample_content_fingerprints(sample)
        sample_source_refs = _normalized_source_refs(sample.get("source_refs") or [])
        inventory_identity = _real_sample_identity(
            sample,
            declared_fingerprints=declared_fingerprints,
            content_fingerprints=content_fingerprints,
            source_refs=sample_source_refs,
        )
        real_inventory.append(inventory_identity)

        reason: str | None = None
        if candidate_fingerprints & (declared_fingerprints | content_fingerprints):
            reason = "candidate_fingerprint_overlap"
        elif candidate_source_refs & sample_source_refs:
            reason = "candidate_source_ref_overlap"
        elif declared_fingerprints and not declared_fingerprints <= fragment_fingerprints:
            reason = "invalid_provenance"
        elif not declared_fingerprints and not sample_source_refs:
            reason = "unverified_provenance"
        else:
            reason = _real_sample_ineligibility_reason(sample)

        if reason is not None:
            excluded_by_reason[reason] = excluded_by_reason.get(reason, 0) + 1
            continue
        included_real.append(sample)
        included_real_identities.append(inventory_identity)

    paired = sorted(
        zip(included_real_identities, included_real, strict=True),
        key=lambda item: canonical_sha256(item[0]),
    )
    included_real_identities = [item[0] for item in paired]
    included_real = [item[1] for item in paired]
    included_real_digests = sorted(
        canonical_sha256(identity) for identity in included_real_identities
    )
    included_case_digests = included_real_digests
    real_inventory_root = canonical_sha256(
        sorted(real_inventory, key=canonical_sha256)
    )
    dataset_root = canonical_sha256(
        {
            "schema": "iteration-evaluation-dataset/v1",
            "included_real_sample_digests": included_real_digests,
        }
    )
    identity = {
        "schema": "iteration-evaluation-dataset/v1",
        "counts": {
            "builtin_included": 0,
            "real_observed": len(real_samples),
            "real_included": len(included_real),
            "real_excluded": len(real_samples) - len(included_real),
            "total_included": len(included_real),
        },
        "excluded_by_reason": dict(sorted(excluded_by_reason.items())),
        "candidate_evidence_sha256": canonical_sha256(
            {
                "example_fingerprints": sorted(candidate_fingerprints),
                "source_refs": sorted(candidate_source_refs),
            }
        ),
        "real_sample_root_sha256": real_inventory_root,
        "included_fingerprint_sha256": canonical_sha256(included_case_digests),
        "dataset_root_sha256": dataset_root,
    }
    return included_real, identity


def _valid_fingerprints(values: Any) -> set[str]:
    if not isinstance(values, (list, tuple, set)):
        return set()
    return {
        normalized
        for value in values
        if isinstance(value, str)
        and len(normalized := value.strip().lower()) == 64
        and all(character in "0123456789abcdef" for character in normalized)
    }


def _normalized_source_refs(values: Any) -> set[str]:
    if not isinstance(values, (list, tuple, set)):
        return set()
    return {
        normalized
        for value in values
        if isinstance(value, str)
        and (normalized := " ".join(value.split()))
    }


def _sample_content_fingerprints(sample: dict[str, Any]) -> tuple[set[str], set[str]]:
    text = str(sample.get("redacted_text") or sample.get("text") or "").strip()
    if not text:
        return set(), set()
    normalized_newlines = text.replace("\r\n", "\n").replace("\r", "\n")
    fragments = {
        fragment.strip()
        for fragment in normalized_newlines.split("\n\n")
        if fragment.strip()
    }
    fragment_fingerprints = {dlp.fingerprint_text(fragment) for fragment in fragments}
    return fragment_fingerprints, fragment_fingerprints | {dlp.fingerprint_text(text)}


def _real_sample_ineligibility_reason(sample: dict[str, Any]) -> str | None:
    if str(sample.get("split") or "quarantine") not in {"validation", "holdout"}:
        return "non_evaluation_split"
    provenance = sample.get("label_provenance")
    if not isinstance(provenance, dict):
        return "unverified_labels"
    if str(provenance.get("status") or "") != "verified":
        return "unverified_labels"
    if str(provenance.get("policy") or "") != "complete":
        return "incomplete_labels"
    if provenance.get("derived_from_prediction") is not False:
        return "prediction_derived_labels"
    labeled_by = str(provenance.get("labeled_by") or "").strip()
    labeled_at = str(provenance.get("labeled_at") or "").strip()
    verified_by = str(provenance.get("verified_by") or "").strip()
    if not labeled_by or not labeled_at or not verified_by or labeled_by == verified_by:
        return "unverified_labels"
    declared_fingerprint = str(provenance.get("label_fingerprint") or "")
    expected_fingerprint = real_sample_label_fingerprint(
        str(sample.get("redacted_text") or ""),
        sample.get("expected_rule_ids") or [],
        sample.get("must_not_hit") or [],
    )
    if declared_fingerprint != expected_fingerprint:
        return "label_fingerprint_mismatch"
    return None


def _real_sample_identity(
    sample: dict[str, Any],
    *,
    declared_fingerprints: set[str],
    content_fingerprints: set[str],
    source_refs: set[str],
) -> dict[str, Any]:
    return {
        "sample_key_sha256": canonical_sha256(
            {
                "sample_id": str(sample.get("sample_id") or ""),
                "name": str(sample.get("name") or ""),
            }
        ),
        "source_label": str(sample.get("source_label") or ""),
        "split": str(sample.get("split") or "quarantine"),
        "review_perspective": str(sample.get("review_perspective") or "neutral"),
        "label_provenance_sha256": canonical_sha256(sample.get("label_provenance") or {}),
        "content_fingerprints": sorted(content_fingerprints),
        "declared_fingerprints": sorted(declared_fingerprints),
        "source_refs_sha256": canonical_sha256(sorted(source_refs)),
        "expected_rule_ids": sorted(str(item) for item in sample.get("expected_rule_ids") or []),
        "must_not_hit": sorted(str(item) for item in sample.get("must_not_hit") or []),
    }


def start_iteration(
    candidate_id: str,
    *,
    mode: str,
    policy: dict[str, Any] | None,
    agent: RuleEngineOwner,
    store: StoreWithViews,
    proposer_actor: str | None = None,
    creation_audit: dict[str, Any] | None = None,
) -> dict[str, Any]:
    _require_iteration_store(store)
    if mode not in {"shadow", "manual", "auto"}:
        raise IterationError("不支持的迭代模式")
    if mode == "auto" and not settings.iteration_auto_promote_enabled:
        raise IterationError("自主迭代 auto 模式未启用")
    candidate_data = next(
        (item for item in store.views.rules.list_rule_candidates("all") if str(item.get("candidate_id")) == candidate_id),
        None,
    )
    if candidate_data is None:
        raise IterationError("规则候选不存在")
    candidate = RuleCandidateItem.model_validate(candidate_data)
    if candidate.status != "open":
        raise IterationError("规则候选已处理")
    if candidate.action not in DEPLOYABLE_CANDIDATE_ACTIONS:
        raise IterationError(
            f"{candidate.action} 候选只能继续收集证据，不能进入规则晋级流程"
        )

    baseline_revision = rule_service.sync_rule_state(agent, store)
    baseline_snapshot = agent.rule_engine.snapshot()
    runtime_state = store.views.rules.get_rule_runtime_state()
    iteration_id = f"iter-{uuid.uuid4().hex[:12]}"
    now = datetime.now(timezone.utc).isoformat()
    active_policy = validate_quality_policy(policy)
    run = {
        "iteration_id": iteration_id,
        "candidate_id": candidate_id,
        "mode": mode,
        "status": "pending",
        "baseline_revision": baseline_revision,
        "baseline_version_id": runtime_state.get("active_version_id") if runtime_state else None,
        "proposer_actor": proposer_actor or candidate.created_by or "legacy-unknown",
        "policy": active_policy,
        "result": {},
        "artifacts": {"baseline_snapshot": baseline_snapshot},
        "created_at": now,
        "updated_at": now,
    }
    atomic_create = getattr(store.views.iterations, "create_iteration_run_with_event_and_audit", None)
    if callable(atomic_create) and creation_audit is not None:
        creation_audit = dict(creation_audit)
        creation_audit["resource_id"] = iteration_id
        atomic_create(run, "iteration.created", {"mode": mode}, creation_audit)
    else:
        store.views.iterations.create_iteration_run(run)
        store.views.iterations.add_iteration_event(iteration_id, "iteration.created", {"mode": mode})
    if store.views.iterations.update_iteration_run_if_status(iteration_id, "pending", {"status": "evaluating"}) is None:
        raise IterationError("迭代状态已被其他操作更新")
    store.views.iterations.add_iteration_event(iteration_id, "iteration.evaluating", {})

    try:
        cases, dataset_identity = _build_isolated_evaluation_dataset(
            candidate,
            store.views.samples.list_real_samples(),
        )
        baseline_summary = evaluation.build_summary_from_cases(cases, trend=[], agent=agent)
        shadow_engine = RuleEngine.from_snapshot(agent.rule_engine.rules_path, baseline_snapshot)
        updated_rule = _apply_candidate_to_engine(candidate, shadow_engine)
        if updated_rule is None:
            raise IterationError("候选对应规则不存在")
        candidate_snapshot = shadow_engine.snapshot()
        candidate_summary = evaluation.build_summary_from_cases(
            cases,
            trend=[],
            agent=SimpleNamespace(rule_engine=shadow_engine),
        )
        baseline_metrics = _summary_metrics(baseline_summary)
        candidate_metrics = _summary_metrics(candidate_summary)
        gate_result = evaluate_quality_gates(baseline_metrics, candidate_metrics, active_policy)
        evaluation_artifact = {
            "baseline": baseline_metrics,
            "candidate": candidate_metrics,
            "quality_gate": gate_result,
            "policy": active_policy,
            "dataset_identity": dataset_identity,
            "candidate_snapshot_sha256": _snapshot_digest(candidate_snapshot),
            "updated_rule": updated_rule,
        }
        result = {
            "baseline": baseline_metrics,
            "candidate": candidate_metrics,
            "quality_gate": gate_result,
            "artifact_sha256": _snapshot_digest(candidate_snapshot),
            "evaluation_artifact_sha256": canonical_sha256(evaluation_artifact),
            "evaluation_dataset_sha256": dataset_identity["dataset_root_sha256"],
            "dataset_identity": dataset_identity,
            "updated_rule": updated_rule,
        }
        final_status = (
            "blocked"
            if not gate_result["passed"]
            else "evaluated"
            if mode == "shadow"
            else "awaiting_approval"
        )
        updated = store.views.iterations.update_iteration_run_if_status(
            iteration_id,
            "evaluating",
            {
                "status": final_status,
                "result": result,
                "artifacts": {
                    "baseline_snapshot": baseline_snapshot,
                    "candidate_snapshot": candidate_snapshot,
                    "evaluation_artifact": evaluation_artifact,
                },
            },
        )
        if updated is None:
            raise IterationError("迭代评估结果写入冲突")
        store.views.iterations.add_iteration_event(
            iteration_id,
            f"iteration.{final_status}",
            {"quality_gate_passed": gate_result["passed"]},
        )
        return updated
    except Exception as exc:
        current = store.views.iterations.get_iteration_run(iteration_id)
        if current and current.get("status") == "evaluating":
            store.views.iterations.update_iteration_run_if_status(
                iteration_id,
                "evaluating",
                {"status": "failed", "result": {"error_code": "iteration_evaluation_failed"}},
            )
            store.views.iterations.add_iteration_event(
                iteration_id,
                "iteration.failed",
                {"error_type": type(exc).__name__},
            )
        raise


def approve_iteration(
    iteration_id: str,
    *,
    actor: str,
    agent: RuleEngineOwner,
    store: StoreWithViews,
    credential_id: str | None = None,
    audit_detail: dict[str, Any] | None = None,
) -> dict[str, Any]:
    _require_iteration_store(store)
    run = store.views.iterations.get_iteration_run(iteration_id)
    if run is None:
        raise IterationError("迭代不存在")
    if run.get("status") != "awaiting_approval":
        raise IterationError("迭代当前不可审批")
    active_policy = validate_quality_policy(dict(run.get("policy") or {}))
    proposer_actor = str(run.get("proposer_actor") or "")
    if proposer_actor and proposer_actor != "legacy-unknown" and proposer_actor == actor:
        raise IterationError("提议者不能审批自己的迭代")
    try:
        canary_service.require_canary_promotion_ready(iteration_id, store)
    except canary_service.CanaryError as exc:
        raise IterationError(str(exc)) from exc
    current_revision = rule_service.sync_rule_state(agent, store)
    if current_revision != int(run["baseline_revision"]):
        raise IterationError("生产规则 revision 已变化，必须重新评估")
    snapshot = dict(run.get("artifacts", {}).get("candidate_snapshot") or {})
    if not snapshot:
        raise IterationError("候选 artifact 不存在")
    artifact_sha256 = str(dict(run.get("result") or {}).get("artifact_sha256") or "")
    if not artifact_sha256 or _snapshot_digest(snapshot) != artifact_sha256:
        raise IterationError("候选 artifact 摘要校验失败")
    evaluation_artifact = dict(run.get("artifacts", {}).get("evaluation_artifact") or {})
    evaluation_artifact_sha256 = str(
        dict(run.get("result") or {}).get("evaluation_artifact_sha256") or ""
    )
    if (
        not evaluation_artifact
        or not evaluation_artifact_sha256
        or canonical_sha256(evaluation_artifact) != evaluation_artifact_sha256
    ):
        raise IterationError("评估 artifact 摘要校验失败")
    artifact_policy = validate_quality_policy(dict(evaluation_artifact.get("policy") or {}))
    if active_policy != artifact_policy:
        raise IterationError("评估 artifact 的质量策略与 iteration 不一致")
    version_id = datetime.now(timezone.utc).strftime("rules-%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
    snapshot["version"] = version_id
    parent_version_id = run.get("baseline_version_id")
    manifest = build_rule_artifact_manifest(
        snapshot=snapshot,
        version_id=version_id,
        parent_version_id=parent_version_id,
        base_revision=current_revision,
        iteration_id=iteration_id,
        evaluation_artifact_sha256=evaluation_artifact_sha256,
    )
    try:
        attestation = create_rule_artifact_attestation(manifest)
    except RuleArtifactError as exc:
        raise IterationError(f"规则 artifact 签名失败: {exc}") from exc
    version = {
        "version_id": version_id,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "message": f"迭代晋级 {iteration_id}",
        "rule_count": len(snapshot.get("rules", [])),
        "snapshot": snapshot,
        "iteration_id": iteration_id,
        "artifact_sha256": _snapshot_digest(snapshot),
        "parent_version_id": parent_version_id,
        "base_revision": current_revision,
        "evaluation_artifact_sha256": evaluation_artifact_sha256,
        "artifact_attestation": attestation,
    }
    promoted = store.views.canary.promote_iteration_and_candidate(
        iteration_id,
        expected_status="awaiting_approval",
        candidate_id=str(run["candidate_id"]),
        version=version,
        snapshot=snapshot,
        expected_revision=current_revision,
        actor=actor,
        credential_id=credential_id,
        audit_detail=audit_detail,
        artifact_sha256=artifact_sha256,
    )
    if promoted is None:
        raise IterationError("审批晋级发生并发冲突")
    rule_service.sync_rule_state(agent, store, force=True)
    return promoted["iteration"]


def rollback_iteration(
    iteration_id: str,
    *,
    actor: str,
    reason: str,
    agent: RuleEngineOwner,
    store: StoreWithViews,
    credential_id: str | None = None,
    audit_detail: dict[str, Any] | None = None,
) -> dict[str, Any]:
    _require_iteration_store(store)
    if not hasattr(store.views.canary, "rollback_iteration_run"):
        raise IterationError("当前存储不支持事务化回滚")
    run = store.views.iterations.get_iteration_run(iteration_id)
    if run is None:
        raise IterationError("迭代不存在")
    if run.get("status") != "promoted":
        raise IterationError("只有已晋级迭代可以回滚")
    runtime_state = store.views.rules.get_rule_runtime_state()
    if not runtime_state or runtime_state.get("active_version_id") != run.get("target_version_id"):
        raise IterationError("生产当前激活版本已不是该迭代版本，不能直接回滚")
    current_revision = rule_service.sync_rule_state(agent, store)
    baseline = dict(run.get("artifacts", {}).get("baseline_snapshot") or {})
    if not baseline:
        raise IterationError("基线 artifact 不存在")
    version_id = datetime.now(timezone.utc).strftime("rules-%Y%m%d-%H%M%S-rollback-") + uuid.uuid4().hex[:6]
    baseline["version"] = version_id
    evaluation_artifact_sha256 = str(
        dict(run.get("result") or {}).get("evaluation_artifact_sha256") or ""
    ) or None
    manifest = build_rule_artifact_manifest(
        snapshot=baseline,
        version_id=version_id,
        parent_version_id=run.get("target_version_id"),
        base_revision=current_revision,
        iteration_id=iteration_id,
        evaluation_artifact_sha256=evaluation_artifact_sha256,
    )
    try:
        attestation = create_rule_artifact_attestation(manifest)
    except RuleArtifactError as exc:
        raise IterationError(f"规则 artifact 签名失败: {exc}") from exc
    version = {
        "version_id": version_id,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "message": f"回滚迭代 {iteration_id}: {reason}",
        "rule_count": len(baseline.get("rules", [])),
        "snapshot": baseline,
        "iteration_id": iteration_id,
        "artifact_sha256": _snapshot_digest(baseline),
        "parent_version_id": run.get("target_version_id"),
        "base_revision": current_revision,
        "evaluation_artifact_sha256": evaluation_artifact_sha256,
        "artifact_attestation": attestation,
    }
    rolled_back = store.views.canary.rollback_iteration_run(
        iteration_id,
        version=version,
        snapshot=baseline,
        expected_revision=current_revision,
        actor=actor,
        credential_id=credential_id,
        audit_detail=audit_detail,
        reason=reason,
    )
    if rolled_back is None:
        raise IterationError("回滚发生并发冲突")
    rule_service.sync_rule_state(agent, store, force=True)
    return rolled_back["iteration"]


def public_iteration(run: dict[str, Any]) -> dict[str, Any]:
    result = dict(run)
    result.pop("artifacts", None)
    return result


def delete_iteration_run(
    iteration_id: str,
    *,
    store: StoreWithViews,
    actor: ActorContext | None = None,
) -> dict[str, Any] | None:
    if not hasattr(store.views.iterations, "delete_iteration_run"):
        raise IterationError("删除迭代需要 PostgreSQL 控制平面")
    try:
        return store.views.iterations.delete_iteration_run(
            iteration_id,
            audit_detail=dlp.redact_data(_actor_audit_detail(actor)),
            actor_id=getattr(actor, "actor_id", None),
            credential_id=getattr(actor, "credential_id", None),
        )
    except ValueError as exc:
        raise IterationError(str(exc)) from exc


def _actor_audit_detail(actor: ActorContext | None) -> dict[str, Any]:
    if actor is None:
        return {}
    return {
        "actor_id": actor.actor_id,
        "actor_roles": sorted(actor.roles),
        "actor_scopes": sorted(actor.scopes),
        "actor_auth_method": actor.auth_method,
        "tenant_id": actor.tenant_id,
        "credential_id": actor.credential_id,
    }


def _summary_metrics(summary: Any) -> dict[str, Any]:
    return {
        "cases": summary.cases,
        "passed": summary.passed,
        "failed": summary.failed,
        "average_recall": summary.average_recall,
        "missed": summary.missed,
        "violations": summary.violations,
        "unexpected": summary.unexpected,
    }


def _snapshot_digest(snapshot: dict[str, Any]) -> str:
    return canonical_sha256(snapshot)


def _candidate_fingerprint(
    rule_id: str,
    action: str,
    recommendation: str,
    examples: list[str],
) -> str:
    payload = {
        "rule_id": rule_id,
        "action": action,
        "recommendation": " ".join(recommendation.split()),
        "examples": sorted({" ".join(item.split()) for item in examples if item.strip()}),
    }
    return hashlib.sha256(
        json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def _apply_candidate_to_engine(candidate: RuleCandidateItem, engine: RuleEngine) -> dict | None:
    if candidate.action not in DEPLOYABLE_CANDIDATE_ACTIONS:
        raise IterationError(
            f"{candidate.action} 候选只能继续收集证据，不能进入规则晋级流程"
        )
    rules = {rule["id"]: rule for rule in engine.list_rules()}
    rule = rules.get(candidate.rule_id)
    if rule is None:
        return None
    patterns = [dlp.redacted_text_to_regex(example) for example in candidate.examples]
    patterns = [pattern for pattern in patterns if pattern]
    updates: dict[str, Any] = {}
    if candidate.action == "narrow":
        if rule.get("type") == "presence":
            levels = ["high", "medium", "low", "info"]
            current = str(rule.get("risk_level", "medium"))
            index = levels.index(current) if current in levels else 1
            updates["risk_level"] = levels[min(index + 1, len(levels) - 1)]
        else:
            updates["none_of"] = _merge_unique(rule.get("none_of", []), patterns)
    elif candidate.action == "promote":
        updates["any_of"] = _merge_unique(rule.get("any_of", []), patterns)
    note = f"受治理迭代({candidate.candidate_id}): {candidate.recommendation}"
    suggestion = str(rule.get("suggestion", ""))
    updates["suggestion"] = suggestion if note in suggestion else f"{suggestion}\n{note}".strip()
    return engine.update_rule(candidate.rule_id, updates)


def _merge_unique(existing: list[str], additions: list[str]) -> list[str]:
    output = [str(item) for item in existing if str(item).strip()]
    seen = set(output)
    for item in additions:
        if item not in seen:
            output.append(item)
            seen.add(item)
    return output


def _is_low_risk_candidate(candidate: RuleCandidateItem, snapshot: dict[str, Any]) -> bool:
    rule: dict[str, Any] = next(
        (item for item in snapshot.get("rules", []) if item.get("id") == candidate.rule_id),
        {},
    )
    return (
        candidate.action == "narrow"
        and rule.get("type") == "pattern"
        and rule.get("risk_level") != "high"
    )


def _require_iteration_store(store: StoreWithViews) -> None:
    required = (
        "create_iteration_run",
        "get_iteration_run",
        "update_iteration_run_if_status",
        "add_iteration_event",
        "promote_iteration_and_candidate",
    )
    for name in required:
        view = view_for(store, name)
        if view is None or not hasattr(view, name):
            raise IterationError("自主迭代需要 PostgreSQL 控制平面")


def _require_autonomous_store(store: StoreWithViews) -> None:
    required = (
        ("rules", "list_rule_candidates"),
        ("rules", "create_rule_candidate"),
        ("iterations", "list_iteration_runs"),
    )
    if any(
        not hasattr(getattr(store.views, aggregate), name)
        for aggregate, name in required
    ):
        raise IterationError("自主循环需要 PostgreSQL 控制平面")
