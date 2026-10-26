"""Synchronous review admission control (backpressure) tests."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.api import app
from app.config import settings
from app.services import reports as report_service
from app.services.exceptions import CapacityError


@pytest.fixture(autouse=True)
def _restore_limit(monkeypatch):
    monkeypatch.setattr(settings, "review_max_concurrency", 4)
    yield


def test_second_concurrent_review_is_rejected(monkeypatch):
    monkeypatch.setattr(settings, "review_max_concurrency", 1)
    gate = report_service._ReviewAdmission()

    with gate.slot():
        with pytest.raises(CapacityError):
            with gate.slot():
                pass  # pragma: no cover - must not run

    # The rejected attempt must not leak capacity.
    with gate.slot():
        pass


def test_zero_means_unlimited(monkeypatch):
    monkeypatch.setattr(settings, "review_max_concurrency", 0)
    gate = report_service._ReviewAdmission()
    with gate.slot():
        with gate.slot():
            pass


def test_slot_is_released_when_the_review_raises(monkeypatch):
    monkeypatch.setattr(settings, "review_max_concurrency", 1)
    gate = report_service._ReviewAdmission()
    with pytest.raises(RuntimeError):
        with gate.slot():
            raise RuntimeError("boom")
    with gate.slot():
        pass


def test_api_returns_429_with_retry_after_when_full(monkeypatch, inmemory_store):
    monkeypatch.setattr(settings, "review_max_concurrency", 1)
    with TestClient(app) as client:
        with report_service.review_admission.slot():
            response = client.post(
                "/review",
                files={"file": ("contract.txt", b"contract body", "text/plain")},
            )
    assert response.status_code == 429
    assert response.headers.get("Retry-After") == "5"
    assert "繁忙" in response.json()["detail"]
