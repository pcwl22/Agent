"""Archive paging parity between the PostgreSQL and local stores."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.models import ReviewReport
from app.storage import InMemoryStore, JsonReportStore


def _report(index: int, created_at: datetime) -> ReviewReport:
    return ReviewReport(
        report_id=f"report-{index}",
        contract_name=f"contract-{index}",
        created_at=created_at,
        full_text="条款一",
    )


@pytest.fixture
def stores(tmp_path):
    return [InMemoryStore(), JsonReportStore(tmp_path / "reports")]


@pytest.mark.parametrize("store_index", [0, 1])
def test_list_report_summaries_paginates(stores, store_index):
    store = stores[store_index]
    base = datetime(2026, 10, 26, 8, 0, tzinfo=timezone.utc)
    reports = [_report(i, base + timedelta(minutes=i)) for i in range(3)]
    for report in reports:
        store.views.reports.save_report(report)

    first = store.views.reports.list_report_summaries(limit=2)
    assert len(first["items"]) == 2
    assert first["has_more"] is True
    assert first["next_cursor"]

    second = store.views.reports.list_report_summaries(limit=2, cursor=first["next_cursor"])
    assert len(second["items"]) == 1
    assert second["has_more"] is False
    assert second["next_cursor"] is None

    seen = [item["report_id"] for item in first["items"] + second["items"]]
    assert seen == ["report-2", "report-1", "report-0"]
    # Projection must stay list-sized: no full text or clauses.
    assert "full_text" not in first["items"][0]
    assert set(first["items"][0]) == {
        "report_id",
        "contract_name",
        "contract_type",
        "created_at",
        "summary",
    }
