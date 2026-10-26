"""Validated contract uploads and paginated metadata."""
from __future__ import annotations

from fastapi.testclient import TestClient
from pathlib import Path

from app.api import app
from app.config import settings
from app.dependencies import get_store
from app.storage import InMemoryStore, JsonReportStore


def test_upload_and_list_contracts(tmp_path, monkeypatch, inmemory_store):
    monkeypatch.setattr(settings, "contract_store_dir", str(tmp_path / "contracts"))
    with TestClient(app) as client:
        first = client.post("/contracts/upload", files={"file": ("a.txt", b"contract A", "text/plain")})
        second = client.post("/contracts/upload", files={"file": ("b.txt", b"contract B", "text/plain")})
        assert first.status_code == second.status_code == 201
        page = client.get("/contracts", params={"limit": 1})
        assert page.status_code == 200
        assert len(page.json()["items"]) == 1
        assert page.json()["has_more"] is True
        next_page = client.get("/contracts", params={"limit": 1, "cursor": page.json()["next_cursor"]})
        assert next_page.status_code == 200
        assert len(next_page.json()["items"]) == 1
        assert {item["contract_id"] for item in page.json()["items"] + next_page.json()["items"]} == {
            first.json()["contract_id"], second.json()["contract_id"]
        }
        assert "file_path" not in first.json()
        assert "sha256" not in first.json()
        record = get_store().views.contracts.get_contract(first.json()["contract_id"])
        assert record is not None
        assert Path(record.file_path).read_bytes() == b"contract A"


def test_local_stores_reject_non_default_tenant(tmp_path):
    from app.contract_records import ContractRecord

    record = ContractRecord(
        contract_id="id", tenant_id="other", user_id="actor", filename="x.txt",
        file_path=str(tmp_path / "x.txt"), sha256="0" * 64,
    )
    for store in (InMemoryStore(), JsonReportStore(tmp_path / "reports")):
        try:
            store.views.contracts.create_contract(record)
        except ValueError:
            pass
        else:
            raise AssertionError("non-default tenant must be rejected")
