"""Report review and archive use cases."""
from __future__ import annotations

import hashlib
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any

from app.ports.review import ContractReviewer
from app.ports.views import StoreWithViews

from app import metrics
from app.services.store_access import (
    audit,
    audit_record,
    delete_jobs_for_report,
    delete_report as delete_stored_report,
    list_stored_reports,
    load_report,
    purge_cached_jobs_for_report,
    save_report,
)
from app.auth import ActorContext
from app.config import settings
from app.models import (
    Clause,
    Evidence,
    Finding,
    ReviewPerspective,
    ReviewReport,
    ReviewStatus,
    RiskSummary,
    SourceType,
)
from app.parser import split_clauses
from app.pagination import paginate_items
from app.report_pdf import render_report_pdf
from app.contract_export import render_modified_contract_docx
from app.logger import get_logger
from app.schemas import ClauseUpdate, CursorPage, ManualFindingCreate, ReportListItem, ReviewStatusUpdate
from app.services.exceptions import (
    CapacityError,
    ConflictError,
    ManualFindingLimitError,
    NotFoundError,
    ValidationError,
)
from app.services import canary as canary_service
from app.services import dlp
from app.services import rules as rule_service
from app.upload_utils import delete_job_payload


logger = get_logger(__name__)


def list_reports(
    store: StoreWithViews,
    *,
    limit: int = 100,
    cursor: str | None = None,
) -> CursorPage[ReportListItem]:
    """Return persisted reports as archive list items."""
    summaries = getattr(store.views.reports, "list_report_summaries", None)
    if callable(summaries):
        # 列表页只需汇总字段;summary 投影避免整份 payload(全文+条款+trace)反序列化
        items: list[ReportListItem] = []
        page = summaries(limit=limit, cursor=cursor)
        for row in page["items"]:
            summary = row.get("summary") or {}
            created = row.get("created_at")
            items.append(
                ReportListItem(
                    report_id=str(row.get("report_id") or ""),
                    contract_name=str(row.get("contract_name") or ""),
                    contract_type=str(row.get("contract_type") or ""),
                    created_at=(
                        created.isoformat() if hasattr(created, "isoformat") else str(created or "")
                    ),
                    total_findings=int(summary.get("total", 0)),
                    high=int(summary.get("high", 0)),
                    medium=int(summary.get("medium", 0)),
                    low=int(summary.get("low", 0)),
                    info=int(summary.get("info", 0)),
                )
            )
        return CursorPage(
            items=items,
            next_cursor=page.get("next_cursor"),
            has_more=bool(page.get("has_more")),
        )
    reports = {report.report_id: report for report in list_stored_reports(store=store)}
    ordered = sorted(reports.values(), key=lambda item: item.created_at, reverse=True)
    raw_items = [
        {
            "report_id": report.report_id,
            "contract_name": report.contract_name,
            "contract_type": report.contract_type,
            "created_at": report.created_at.isoformat(),
            "total_findings": report.summary.total,
            "high": report.summary.high,
            "medium": report.summary.medium,
            "low": report.summary.low,
            "info": report.summary.info,
        }
        for report in ordered
    ]
    page = paginate_items(
        raw_items,
        limit=limit,
        cursor=cursor,
        id_key="report_id",
        descending=True,
    )
    return CursorPage(
        items=[ReportListItem(**item) for item in page["items"]],
        next_cursor=page["next_cursor"],
        has_more=page["has_more"],
    )


class _ReviewAdmission:
    """Bound concurrent synchronous reviews in this process.

    A review can hold a request for minutes when an LLM is configured. Without a
    ceiling, a burst of uploads saturates the threadpool and every other endpoint
    (health checks, listings, logins) queues behind it. The gate rejects instead
    of queueing so the API can answer 429 + Retry-After.

    The limit is read from settings on every call so tests and configuration
    reloads take effect without rebuilding the semaphore owner.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._limit: int | None = None
        self._semaphore: threading.BoundedSemaphore | None = None

    def _budget(self) -> threading.BoundedSemaphore | None:
        limit = int(settings.review_max_concurrency)
        with self._lock:
            if limit != self._limit:
                self._limit = limit
                self._semaphore = threading.BoundedSemaphore(limit) if limit > 0 else None
            return self._semaphore

    @contextmanager
    def slot(self):
        semaphore = self._budget()
        if semaphore is not None and not semaphore.acquire(blocking=False):
            metrics.review_admission_rejections_total.inc()
            raise CapacityError()
        metrics.review_inflight.inc()
        try:
            yield
        finally:
            metrics.review_inflight.dec()
            if semaphore is not None:
                semaphore.release()


review_admission = _ReviewAdmission()


def review_contract(
    *,
    data: bytes,
    filename: str,
    span_extraction: bool,
    review_perspective: ReviewPerspective,
    agent: ContractReviewer,
    store: StoreWithViews,
    actor: ActorContext | None = None,
) -> ReviewReport:
    """Run the review pipeline under the process-wide admission budget."""
    with review_admission.slot():
        return _review_contract(
            data=data,
            filename=filename,
            span_extraction=span_extraction,
            review_perspective=review_perspective,
            agent=agent,
            store=store,
            actor=actor,
        )


def _review_contract(
    *,
    data: bytes,
    filename: str,
    span_extraction: bool,
    review_perspective: ReviewPerspective,
    agent: ContractReviewer,
    store: StoreWithViews,
    actor: ActorContext | None = None,
) -> ReviewReport:
    """Run the review pipeline and persist the resulting report."""
    rule_service.sync_rule_state(agent, store)
    report = agent.review(
        data,
        filename,
        use_span_extraction=span_extraction,
        review_perspective=review_perspective,
    )
    audit_entry = audit_record(
        "report.create",
        "report",
        report.report_id,
        {"filename": filename, "review_perspective": review_perspective.value},
        actor=actor,
    )
    atomic_create = getattr(store.views.reports, "save_report_with_audit", None)
    if callable(atomic_create):
        atomic_create(report, audit_entry)
    else:
        save_report(report, store=store)
        audit(
            "report.create",
            "report",
            report.report_id,
            {"filename": filename, "review_perspective": review_perspective.value},
            store=store,
            actor=actor,
        )
    canary_service.observe_report(report=report, agent=agent, store=store)
    return report


def get_report(report_id: str, store: StoreWithViews, *, actor: ActorContext | None = None) -> ReviewReport:
    """Load one persisted report."""
    report = load_report(report_id, store=store)
    if report is None:
        raise NotFoundError("报告不存在或已过期")
    audit("report.view", "report", report.report_id, store=store, actor=actor)
    return report


def delete_report(
    report_id: str,
    store: StoreWithViews,
    *,
    actor: ActorContext | None = None,
) -> dict[str, str]:
    """Delete a persisted report and any jobs that point to it."""
    atomic_with_payloads = getattr(store.views.reports, "delete_report_with_jobs_and_payloads", None)
    if callable(atomic_with_payloads):
        deleted, payload_paths = atomic_with_payloads(
            report_id,
            audit_detail=dlp.redact_data(_actor_audit_detail(actor)),
            actor_id=getattr(actor, "actor_id", None),
            credential_id=getattr(actor, "credential_id", None),
        )
        purge_cached_jobs_for_report(report_id)
        if not deleted:
            raise NotFoundError("报告不存在")
        for payload_path in payload_paths:
            try:
                delete_job_payload(payload_path)
            except OSError:
                logger.exception("报告删除后的任务载荷清理失败: %s", payload_path)
            else:
                complete_cleanup = getattr(
                    store, "complete_job_payload_cleanup_by_path", None
                )
                if callable(complete_cleanup):
                    try:
                        complete_cleanup(payload_path)
                    except Exception:  # noqa: BLE001
                        logger.exception(
                            "报告删除后的载荷清理队列确认失败: %s", payload_path
                        )
        return {"status": "deleted", "report_id": report_id}

    atomic = getattr(store.views.reports, "delete_report_with_jobs", None)
    if callable(atomic):
        # 单事务删除 + 原子审计:破坏性动作的审计写入失败时,删除一并回滚,
        # 与 /security/policy 宣称的 append-only 审计承诺保持一致。
        deleted = atomic(
            report_id,
            audit_detail=dlp.redact_data(_actor_audit_detail(actor)),
            actor_id=getattr(actor, "actor_id", None),
            credential_id=getattr(actor, "credential_id", None),
        )
        purge_cached_jobs_for_report(report_id)
        if not deleted:
            raise NotFoundError("报告不存在")
        return {"status": "deleted", "report_id": report_id}
    deleted = delete_stored_report(report_id, store=store)
    delete_jobs_for_report(report_id, store=store)
    if not deleted:
        raise NotFoundError("报告不存在")
    audit("report.delete", "report", report_id, store=store, actor=actor)
    return {"status": "deleted", "report_id": report_id}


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


def report_pdf(report_id: str, store: StoreWithViews, *, actor: ActorContext | None = None) -> bytes:
    """Render a persisted report to PDF bytes."""
    report = load_report(report_id, store=store)
    if report is None:
        raise NotFoundError("报告不存在或已过期")
    audit("report.download_pdf", "report", report.report_id, store=store, actor=actor)
    return render_report_pdf(report)


def export_report(report_id: str, format: str, store: StoreWithViews, *, actor: ActorContext | None = None) -> tuple[bytes, str]:
    from app.tools.export_tools import render_report_docx, render_report_markdown
    renderers = {
        "markdown": (lambda report: render_report_markdown(report).encode("utf-8"), "text/markdown; charset=utf-8"),
        "docx": (render_report_docx, "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
        "pdf": (render_report_pdf, "application/pdf"),
    }
    renderer, media_type = renderers[format]
    report = load_report(report_id, store=store)
    if report is None:
        raise NotFoundError("报告不存在或已过期")
    audit(f"report.download_{format}", "report", report_id, store=store, actor=actor)
    return renderer(report), media_type


def modified_contract_docx(
    report_id: str,
    store: StoreWithViews,
    *,
    actor: ActorContext | None = None,
) -> bytes:
    """Export the current, potentially edited contract text as DOCX."""
    report = load_report(report_id, store=store)
    if report is None:
        raise NotFoundError("报告不存在或已过期")
    audit(
        "report.download_modified_contract",
        "report",
        report.report_id,
        store=store,
        actor=actor,
    )
    return render_modified_contract_docx(report)


def update_finding_status(
    report_id: str,
    finding_id: str,
    body: ReviewStatusUpdate,
    store: StoreWithViews,
    *,
    actor: ActorContext | None = None,
) -> ReviewReport:
    """Update the human review status for one finding."""
    report = _load_report_or_raise(report_id, store)
    original_revision = _expected_revision(report, body.expected_revision)
    for finding in report.findings:
        if finding.id == finding_id:
            finding.review_status = body.status
            _save_mutation(
                report,
                original_revision,
                store,
                audit_action="finding.update_status",
                audit_resource_type="finding",
                audit_resource_id=finding_id,
                audit_detail={"report_id": report_id, "status": body.status.value},
                actor=actor,
            )
            return report
    raise NotFoundError("发现项不存在")


def add_manual_finding(
    report_id: str,
    body: ManualFindingCreate,
    store: StoreWithViews,
    *,
    actor: ActorContext | None = None,
) -> ReviewReport:
    """Add a human-recorded finding that the machine review missed."""
    title = body.title.strip()
    detail = body.detail.strip()
    if not title:
        raise ValidationError("发现标题不能为空")
    if not detail:
        raise ValidationError("问题说明不能为空")

    report = _load_report_or_raise(report_id, store)
    original_revision = _expected_revision(report, body.expected_revision)
    manual_count = sum(
        1 for finding in report.findings if finding.metadata.get("manual") is True
    )
    if manual_count >= settings.max_manual_findings_per_report:
        raise ManualFindingLimitError("人工发现项数量已达到报告上限")
    clause_id = body.clause_id.strip() if body.clause_id else None
    if clause_id and not any(clause.id == clause_id for clause in report.clauses):
        raise NotFoundError("关联条款不存在")

    finding = Finding(
        id=_next_manual_finding_id(report),
        finding_type=body.finding_type,
        risk_level=body.risk_level,
        title=title,
        detail=detail,
        suggestion=body.suggestion.strip(),
        clause_id=clause_id,
        evidence=Evidence(
            source_type=SourceType.MANUAL,
            rule_id=None,
            reference="人工补充发现",
            quote=(body.quote.strip() if body.quote else None),
        ),
        metadata={"manual": True},
        review_status=body.review_status,
    )
    report.findings.append(finding)
    report.summary = RiskSummary.from_findings(report.findings)
    _save_mutation(
        report,
        original_revision,
        store,
        audit_action="finding.manual_create",
        audit_resource_type="finding",
        audit_resource_id=finding.id,
        audit_detail={
            "report_id": report_id,
            "risk_level": body.risk_level.value,
            "clause_id": clause_id,
        },
        actor=actor,
    )
    return report


def update_clause_text(
    report_id: str,
    clause_id: str,
    body: ClauseUpdate,
    store: StoreWithViews,
    *,
    actor: ActorContext | None = None,
) -> ReviewReport:
    """Modify report clause text and optionally mark a related finding resolved."""
    new_text = body.text.strip()
    if not new_text:
        raise ValidationError("条款内容不能为空")

    report = _load_report_or_raise(report_id, store)
    original_revision = _expected_revision(report, body.expected_revision)
    if body.finding_id:
        _finding_or_raise(report, body.finding_id)
    old_clauses = [clause.model_copy(deep=True) for clause in report.clauses]
    if clause_id == "__append__":
        separator = "\n\n" if report.full_text.strip() else ""
        report.full_text = f"{report.full_text.rstrip()}{separator}{new_text}"
        report.clauses, clause_mapping = _stabilize_clause_ids(old_clauses, split_clauses(report.full_text))
        _remap_finding_clauses(report, clause_mapping)
        if body.finding_id:
            _mark_finding_resolved(report, body.finding_id, clause_id, "", new_text)
        _record_clause_modification(
            report,
            clause_id=clause_id,
            old_text="",
            new_text=new_text,
            next_revision=original_revision + 1,
        )
        _persist_clause_update(
            report, report_id, clause_id, body.finding_id, original_revision, store, actor
        )
        return report

    clause = next((item for item in report.clauses if item.id == clause_id), None)
    if clause is None:
        raise NotFoundError("条款不存在")

    old_text = clause.text
    _invalidate_old_automatic_findings(
        report,
        clause_id=clause_id,
        selected_finding_id=body.finding_id,
        next_revision=original_revision + 1,
    )
    if 0 <= clause.char_start <= clause.char_end <= len(report.full_text):
        report.full_text = (
            report.full_text[: clause.char_start]
            + new_text
            + report.full_text[clause.char_end :]
        )
    else:
        report.full_text = report.full_text.replace(old_text, new_text, 1)

    report.clauses, clause_mapping = _stabilize_clause_ids(old_clauses, split_clauses(report.full_text))
    _remap_finding_clauses(report, clause_mapping)
    if body.finding_id:
        _mark_finding_resolved(report, body.finding_id, clause_id, old_text, new_text)
    _record_clause_modification(
        report,
        clause_id=clause_id,
        old_text=old_text,
        new_text=new_text,
        next_revision=original_revision + 1,
    )
    _persist_clause_update(
        report, report_id, clause_id, body.finding_id, original_revision, store, actor
    )
    return report


def _load_report_or_raise(report_id: str, store: StoreWithViews) -> ReviewReport:
    report = load_report(report_id, store=store)
    if report is None:
        raise NotFoundError("报告不存在或已过期")
    return report


def _next_manual_finding_id(report: ReviewReport) -> str:
    existing = {finding.id for finding in report.findings}
    index = len(report.findings) + 1
    while True:
        candidate = f"f-{index:03d}"
        if candidate not in existing:
            return candidate
        index += 1


def _mark_finding_resolved(
    report: ReviewReport,
    finding_id: str,
    clause_id: str,
    old_text: str,
    new_text: str,
) -> None:
    for finding in report.findings:
        if finding.id == finding_id:
            finding.review_status = ReviewStatus.RESOLVED
            finding.metadata["modified_clause"] = {
                "clause_id": clause_id,
                "old_text": old_text,
                "new_text": new_text,
            }
            break


def _finding_or_raise(report: ReviewReport, finding_id: str) -> Finding:
    finding = next((item for item in report.findings if item.id == finding_id), None)
    if finding is None:
        raise NotFoundError("发现项不存在")
    return finding


def _invalidate_old_automatic_findings(
    report: ReviewReport,
    *,
    clause_id: str,
    selected_finding_id: str | None,
    next_revision: int,
) -> None:
    for finding in report.findings:
        if finding.id == selected_finding_id or finding.clause_id != clause_id:
            continue
        if finding.evidence.source_type == SourceType.MANUAL:
            continue
        finding.review_status = ReviewStatus.RESOLVED
        finding.metadata["invalidated_by_clause_edit"] = {
            "clause_id": clause_id,
            "revision": next_revision,
        }


def _record_clause_modification(
    report: ReviewReport,
    *,
    clause_id: str,
    old_text: str,
    new_text: str,
    next_revision: int,
) -> None:
    if len(report.modification_history) >= settings.max_modification_history_entries:
        raise ValidationError("条款修改历史已达到报告上限")
    report.current_text_sha256 = hashlib.sha256(report.full_text.encode("utf-8")).hexdigest()
    report.modification_history.append(
        {
            "clause_id": clause_id,
            "old_text": old_text,
            "new_text": new_text,
            "revision": next_revision,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
    )


def _persist_clause_update(
    report: ReviewReport,
    report_id: str,
    clause_id: str,
    finding_id: str | None,
    original_revision: int,
    store: StoreWithViews,
    actor: ActorContext | None,
) -> None:
    _save_mutation(
        report,
        original_revision,
        store,
        audit_action="clause.update",
        audit_resource_type="report",
        audit_resource_id=report_id,
        audit_detail={
            "clause_id": clause_id,
            "finding_id": finding_id,
            "revision": original_revision + 1,
        },
        actor=actor,
    )


def _expected_revision(report: ReviewReport, expected_revision: int | None) -> int:
    if expected_revision is not None and expected_revision != report.revision:
        raise ConflictError("报告已被其他操作更新，请刷新后重试")
    return report.revision


def _save_mutation(
    report: ReviewReport,
    original_revision: int,
    store: StoreWithViews,
    *,
    audit_action: str,
    audit_resource_type: str,
    audit_resource_id: str,
    audit_detail: dict[str, Any],
    actor: ActorContext | None,
) -> None:
    serialized_size = len(report.model_dump_json().encode("utf-8"))
    if serialized_size > settings.max_report_serialized_bytes:
        raise ValidationError("报告内容已超过允许的存储上限")
    report.revision = original_revision + 1
    # 保证 updated_at 单调递增:粗分辨率时钟(Windows ~1ms)下,创建与本次改动
    # 可能落在同一时刻,直接赋值会让 updated_at 不前进。取「now 与上一时刻+1µs
    # 的较大值」,使每次修订的时间戳严格大于上一版本。
    now = datetime.now(timezone.utc)
    previous = report.updated_at
    if previous is not None and now <= previous:
        now = previous + timedelta(microseconds=1)
    report.updated_at = now
    atomic = getattr(store.views.reports, "save_report_if_revision_with_audit", None)
    if callable(atomic):
        detail = dlp.redact_data({**audit_detail, **_actor_audit_detail(actor)})
        saved = atomic(
            report,
            original_revision,
            audit_action=audit_action,
            audit_resource_type=audit_resource_type,
            audit_resource_id=audit_resource_id,
            audit_detail=detail,
            actor_id=getattr(actor, "actor_id", "system:application"),
            credential_id=getattr(actor, "credential_id", "internal"),
        )
    else:
        saved = save_report(report, store=store, expected_revision=original_revision)
    if not saved:
        raise ConflictError("报告已被其他操作更新，请刷新后重试")
    if not callable(atomic):
        audit(
            audit_action,
            audit_resource_type,
            audit_resource_id,
            audit_detail,
            store=store,
            actor=actor,
        )


def _stabilize_clause_ids(
    old_clauses: list[Clause],
    new_clauses: list[Clause],
) -> tuple[list[Clause], dict[str, str]]:
    mapping: dict[str, str] = {}
    used_new: set[int] = set()

    def assign(old_clause: Clause, new_index: int) -> None:
        new_clauses[new_index].id = old_clause.id
        mapping[old_clause.id] = old_clause.id
        used_new.add(new_index)

    for old_clause in old_clauses:
        for index, new_clause in enumerate(new_clauses):
            if index not in used_new and new_clause.text == old_clause.text:
                assign(old_clause, index)
                break

    for old_clause in old_clauses:
        if old_clause.id in mapping or not old_clause.heading:
            continue
        candidates = [
            index
            for index, new_clause in enumerate(new_clauses)
            if index not in used_new and new_clause.heading == old_clause.heading
        ]
        if candidates:
            assign(old_clause, min(candidates, key=lambda index: abs(index - old_clause.index)))

    for old_clause in old_clauses:
        if old_clause.id in mapping:
            continue
        if old_clause.index < len(new_clauses) and old_clause.index not in used_new:
            assign(old_clause, old_clause.index)

    used_ids = {
        clause.id for index, clause in enumerate(new_clauses) if index in used_new
    }
    next_index = 1
    for index, clause in enumerate(new_clauses):
        clause.index = index
        if index in used_new:
            continue
        while f"c-{next_index:03d}" in used_ids:
            next_index += 1
        clause.id = f"c-{next_index:03d}"
        used_ids.add(clause.id)
        next_index += 1
    return new_clauses, mapping


def _remap_finding_clauses(report: ReviewReport, mapping: dict[str, str]) -> None:
    for finding in report.findings:
        if not finding.clause_id:
            continue
        if finding.clause_id in mapping:
            finding.clause_id = mapping[finding.clause_id]
            continue
        finding.metadata.setdefault("orphaned_clause_id", finding.clause_id)
        finding.clause_id = None
