"""Document stage implementation."""

from __future__ import annotations

from app.graph.state import ContractState
from app.review.context import ReviewContext
import hashlib
import time
import uuid
from app.logger import get_logger
from app.models import ReviewPerspective, TraceStep
from app.review_roles import get_review_role
from app.tools.document_tools import extract_document_text

logger = get_logger(__name__)


def prepare(context: ReviewContext, state: ContractState) -> ContractState:
    """Initialize graph state for this tenant and review."""
    role = get_review_role(state.get("review_perspective", ReviewPerspective.NEUTRAL))
    snapshot = context.rule_engine.capture_execution_snapshot()
    trace = [
        TraceStep(
            step="review_role",
            detail=(
                f"审查角色: {role.label}; "
                f"我方别名: {('/'.join(role.self_aliases) if role.self_aliases else '无预设')}"
            ),
        )
    ]
    filename = state["filename"]
    logger.info(
        "开始审查合同: filename_sha256=%s (report_id=%s)",
        hashlib.sha256(filename.encode("utf-8")).hexdigest()[:12],
        state.get("report_id"),
    )
    return {
        **state,
        "review_started": time.perf_counter(),
        "trace": trace,
        "report_id": f"rpt-{uuid.uuid4().hex}",
        "rule_snapshot": snapshot,
        "artifact_identity": dict(snapshot.artifact_identity or {}),
        "role": role,
        "perspective": role.perspective,
    }


def parse(context: ReviewContext, state: ContractState) -> ContractState:
    trace = state["trace"]
    full_text = context._step(
        trace,
        "parse",
        lambda: extract_document_text(state["file_path"], state["filename"]),
        summary=lambda value: f"提取正文 {len(value)} 字",
    )
    if full_text and full_text.strip():
        return {**state, "full_text": full_text, "document_text": full_text}
    trace[-1].status = "failed"
    trace[-1].error_code = "PARSE_EMPTY"
    trace[-1].detail = "未能提取到有效文本,审查终止"
    return {**state, "full_text": "", "document_text": "", "terminal": True}
