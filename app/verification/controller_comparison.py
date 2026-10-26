"""Frozen controller/role comparison and receipt-derived service circuit."""

import json

from app.verification.request_journal import JournalBudget

VERSION = "controller-comparison/v1"
SPECS = {
    "initial": ("initial", "initial"),
    "strict_self": ("strict", "self"),
    "reliable_self": ("reliable", "self"),
    "reliable_reviewer": ("reliable", "reviewer"),
    "strict_reviewer": ("strict", "reviewer"),
}
DEFAULT_ORDER = tuple(SPECS)
SERVICE_POLICY = {
    "schema_version": "receipt-service-circuit/v1",
    "window": 5,
    "error_limit": 3,
    "errors": ["TIMEOUT", "CONNECTION_ERROR", "INVALID_PROVIDER_RESPONSE"],
    "include_http_5xx": True,
    "scope": "all arms; actual completed receipts; sticky across restarts",
}


def validate_order(order):
    if len(order) != len(SPECS) or set(order) != set(SPECS) or order[0] != "initial":
        raise ValueError("comparison requires initial then each of four branches once")
    return tuple(order)


def service_error(payload):
    if payload.get("kind") != "error":
        return False
    code = payload["code"]
    return code in SERVICE_POLICY["errors"] or (
        len(code) == 8 and code.startswith("HTTP_5") and code[5:].isdigit()
    )


def circuit_trigger(payloads):
    return sum(service_error(p) for p in payloads[-5:]) >= 3


class ServiceBudget(JournalBudget):
    def receipt_abort(self, receipt):
        # Called before committing the new receipt. Stop and receipt are atomic.
        rows = self.journal.db.execute(
            "SELECT receipt FROM requests WHERE state='done' ORDER BY sent_at DESC,rowid DESC LIMIT 4"
        ).fetchall()
        payloads = [json.loads(r[0]) for r in reversed(rows)] + [receipt]
        return "SERVICE_ERROR_CIRCUIT_OPEN" if circuit_trigger(payloads) else ""
