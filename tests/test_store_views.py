"""The aggregate registry must stay in sync with the adapters and the views."""
from __future__ import annotations

import ast
import pathlib

import pytest

from app.models import ReviewReport
from app.ports.views import (
    AGGREGATE_METHODS,
    AggregateView,
    StoreViews,
    attach_aggregate_views,
)
from app.postgres_store import PostgresStore
from app.storage import InMemoryStore, JsonReportStore

MODULE_DIR = pathlib.Path(__file__).resolve().parents[1] / "app" / "repositories" / "postgres"


def _aggregate_methods(module_path: pathlib.Path, aggregate: str) -> set[str]:
    """Aggregate methods are private on the adapter; views expose the public name."""
    tree = ast.parse(module_path.read_text(encoding="utf-8"))
    expected = AGGREGATE_METHODS[aggregate]
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            for item in node.body:
                if not isinstance(item, ast.FunctionDef):
                    continue
                if item.name.startswith("_") and item.name[1:] in expected:
                    names.add(item.name[1:])
    return names


@pytest.mark.parametrize("aggregate", sorted(AGGREGATE_METHODS))
def test_registry_matches_repository_module(aggregate):
    module = MODULE_DIR / f"{aggregate}.py"
    assert module.is_file(), f"missing repository module for {aggregate}"
    assert AGGREGATE_METHODS[aggregate] == _aggregate_methods(module, aggregate)


def test_registry_covers_every_postgres_store_method():
    aggregate_methods = {m for methods in AGGREGATE_METHODS.values() for m in methods}
    # Only tenant binding and lifecycle stay public on the adapter itself.
    public = {
        name
        for name in dir(PostgresStore)
        if not name.startswith("_") and callable(getattr(PostgresStore, name, None))
    }
    assert public == {"for_tenant", "close"}
    assert all(hasattr(PostgresStore, "_" + method) for method in aggregate_methods)


def test_views_are_attached_to_every_adapter(tmp_path):
    adapters = [InMemoryStore(), JsonReportStore(tmp_path / "reports")]
    for store in adapters:
        assert isinstance(store.views, StoreViews)
        for aggregate in AGGREGATE_METHODS:
            assert isinstance(getattr(store.views, aggregate), AggregateView)


def test_views_namespace_can_be_attached_to_a_bare_object():
    class Bare:
        pass

    store = attach_aggregate_views(Bare())
    assert isinstance(store.views, StoreViews)
    with pytest.raises(AttributeError):
        store.views.reports.save_report


def test_view_rejects_methods_from_other_aggregates():
    store = InMemoryStore()
    assert callable(store.views.reports.save_report)
    with pytest.raises(AttributeError, match="does not expose"):
        store.views.reports.save_job
    with pytest.raises(AttributeError, match="does not expose"):
        store.views.jobs.get_report


def test_unknown_aggregate_is_rejected():
    with pytest.raises(AttributeError, match="unknown store aggregate"):
        InMemoryStore().views.does_not_exist


def test_view_dir_lists_only_its_own_methods():
    view = InMemoryStore().views.rules
    assert set(dir(view)) == set(AGGREGATE_METHODS["rules"])


def test_views_share_the_underlying_adapter(tmp_path):
    store = JsonReportStore(tmp_path / "reports")
    report = ReviewReport(report_id="r1", contract_name="c1", full_text="text")
    store.views.reports.save_report(report)
    assert store.views.reports.get_report("r1").report_id == "r1"
