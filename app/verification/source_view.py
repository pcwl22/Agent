"""Opt-in citation mapping derived only from exact returned source intervals."""

from app.verification.tools import ToolResult

VERSION = "returned-span-map-v1"


def citation_spans(task, raw):
    result = ToolResult.model_validate(raw)
    if (result.document_id, result.document_sha256) != (
        task.document_id,
        task.document_sha256,
    ):
        raise ValueError("source view document mismatch")
    if result.status != "ok":
        if result.passages:
            raise ValueError("failed tool supplied source")
        return []
    for p in result.passages:
        if (
            not 0 <= p.start < p.end <= len(task.text)
            or p.text != task.text[p.start : p.end]
        ):
            raise ValueError("source view text mismatch")
    # Do not expose the rest of a partially read span, or infer visibility from IDs.
    return [
        {
            "span_id": s.span_id,
            "start": s.start,
            "end": s.end,
            "text": task.text[s.start : s.end],
        }
        for s in task.spans
        if any(p.start <= s.start and s.end <= p.end for p in result.passages)
    ]


def tool_payload(task, raw, enabled=False):
    payload = {"tool_result": raw}
    if enabled:
        payload["citation_view"] = {
            "version": VERSION,
            "spans": citation_spans(task, raw),
        }
    return payload


def validate_view(task, payload):
    if "citation_view" in payload and payload != tool_payload(
        task, payload["tool_result"], True
    ):
        raise ValueError("citation view differs from returned source")
