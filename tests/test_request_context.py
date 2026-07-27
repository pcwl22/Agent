from fastapi.testclient import TestClient


def test_request_id_is_generated_and_returned():
    from app import api

    response = TestClient(api.app).get("/health/live")

    request_id = response.headers.get("x-request-id")
    assert response.status_code == 200
    assert request_id
    assert len(request_id) == 32


def test_request_id_safe_proxy_value_is_preserved():
    from app import api

    response = TestClient(api.app).get(
        "/health/live",
        headers={"X-Request-ID": "trace-2026.07.22:abc"},
    )

    assert response.headers["x-request-id"] == "trace-2026.07.22:abc"


def test_state_changing_request_rejects_untrusted_origin():
    from app import api

    response = TestClient(api.app).post(
        "/auth/logout",
        headers={"Origin": "https://evil.example"},
    )

    assert response.status_code == 403
    assert response.json()["detail"] == "请求来源不被允许"
    assert response.headers["x-request-id"]


def test_state_changing_request_accepts_configured_origin():
    from app import api

    response = TestClient(api.app).post(
        "/auth/logout",
        headers={"Origin": "http://127.0.0.1:5173"},
    )

    assert response.status_code == 200


def test_request_id_rejects_log_injection_value():
    from app.request_context import resolve_request_id

    resolved = resolve_request_id("bad\nforged-log-entry")

    assert resolved != "bad\nforged-log-entry"
    assert len(resolved) == 32


def test_audit_record_inherits_request_context():
    from app.api_helpers import audit_record
    from app.request_context import RequestContext, reset_request_context, set_request_context

    token = set_request_context(
        RequestContext(request_id="audit-request", method="PATCH", path="/report/r-1")
    )
    try:
        record = audit_record("report.update", "report", "r-1")
    finally:
        reset_request_context(token)

    assert record["request_id"] == "audit-request"
    assert record["request_method"] == "PATCH"
    assert record["request_path"] == "/report/r-1"
    assert record["detail"]["request_id"] == "audit-request"
