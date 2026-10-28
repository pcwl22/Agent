"""Guards the dependency direction documented in docs/specs/spec_layered_decoupling.md.

The API layer talks HTTP, the service layer orchestrates use cases, and neither
may reach around the ports into a concrete adapter. These checks are static: they
parse imports and fail with the offending module path, so a violation is obvious
in code review and CI.
"""
from __future__ import annotations

import ast
import importlib.util
import pathlib

import pytest

from app.ports.views import AGGREGATE_METHODS

APP = pathlib.Path(__file__).resolve().parents[1] / "app"


def _imported_modules(path: pathlib.Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if node.level:
                package = ".".join(path.parent.relative_to(APP.parent).parts)
                module = importlib.util.resolve_name("." * node.level + module, package)
            if module:
                modules.add(module)
                modules.update(f"{module}.{alias.name}" for alias in node.names if alias.name != "*")
    return modules


def _violations(package: str, forbidden: tuple[str, ...]) -> list[str]:
    found: list[str] = []
    for path in sorted((APP / package).rglob("*.py")):
        for module in sorted(_imported_modules(path)):
            if module in forbidden or module.startswith(tuple(f + "." for f in forbidden)):
                found.append(f"{path.relative_to(APP.parent)} -> {module}")
    return found


@pytest.mark.parametrize("source", [
    "import fastapi",
    "from fastapi import Depends",
    "import fastapi.routing",
    "from app import storage",
    "from app.storage import JsonReportStore",
    "from ... import storage",
    "from ...storage import JsonReportStore",
])
def test_boundary_guard_detects_forbidden_imports_in_nested_modules(tmp_path, monkeypatch, source):
    root = tmp_path / "app"
    nested = root / "services" / "nested"
    nested.mkdir(parents=True)
    (nested / "example.py").write_text(source, encoding="utf-8")
    monkeypatch.setitem(globals(), "APP", root)
    assert _violations("services", ("fastapi", "app.storage"))


def test_boundary_guard_allows_unrelated_and_similarly_named_modules(tmp_path, monkeypatch):
    root = tmp_path / "app"
    nested = root / "services" / "nested"
    nested.mkdir(parents=True)
    (nested / "example.py").write_text(
        "import fastapi_helpers\nfrom ...ports import store\nfrom app.storage_utils import helper\n",
        encoding="utf-8",
    )
    monkeypatch.setitem(globals(), "APP", root)
    assert _violations("services", ("fastapi", "app.storage")) == []


def test_services_do_not_import_the_http_layer():
    assert _violations("services", ("fastapi", "starlette", "app.api_helpers", "app.dependencies")) == []


def test_runtime_does_not_import_the_http_layer():
    forbidden = ("fastapi", "starlette", "app.dependencies")
    imports = _imported_modules(APP / "runtime.py")
    assert not {
        module for module in imports
        if module in forbidden or module.startswith(tuple(f + "." for f in forbidden))
    }


def test_services_do_not_import_concrete_adapters():
    assert _violations("services", ("app.postgres_store", "app.storage", "app.repositories")) == []


def test_review_stages_do_not_import_the_orchestrator_or_http_assembly():
    assert _violations(
        "review",
        ("app.agent", "app.runtime", "app.dependencies", "fastapi", "starlette"),
    ) == []


def test_routers_do_not_import_concrete_adapters():
    assert _violations("routers", ("app.postgres_store", "app.storage", "app.repositories")) == []


def test_ports_do_not_import_adapters_or_http():
    assert _violations("ports", ("app.postgres_store", "app.storage", "app.repositories", "fastapi", "starlette")) == []


_AGGREGATE_ATTRS = frozenset(AGGREGATE_METHODS)
# Infrastructure attributes plus legacy aliases kept by the local stores.
_INFRA_ATTRS = {"root", "database_url", "tenant_id", "views", "for_tenant", "close",
                "save", "get", "list", "delete"}


def _store_attr_nodes():
    for package in ("services", "routers"):
        for path in sorted((APP / package).rglob("*.py")):
            source = path.read_text(encoding="utf-8")
            for node in ast.walk(ast.parse(source)):
                if (
                    isinstance(node, ast.Attribute)
                    and isinstance(node.value, ast.Name)
                    and node.value.id in {"store", "tenant_store"}
                ):
                    yield path, node


def test_services_and_routers_reach_the_store_only_through_views():
    """Direct calls such as `store.save_report(...)` must fail this guard."""
    offenders = [
        f"{path.relative_to(APP.parent)}:{node.lineno} {node.value.id}.{node.attr}"
        for path, node in _store_attr_nodes()
        if node.attr not in _INFRA_ATTRS and not node.attr.startswith("_")
    ]
    assert offenders == [], offenders


def test_view_access_uses_a_known_aggregate():
    offenders: list[str] = []
    for package in ("services", "routers"):
        for path in sorted((APP / package).rglob("*.py")):
            source = path.read_text(encoding="utf-8")
            for node in ast.walk(ast.parse(source)):
                # store.views.<aggregate>.<method>
                if (
                    isinstance(node, ast.Attribute)
                    and isinstance(node.value, ast.Attribute)
                    and node.value.attr == "views"
                    and isinstance(node.value.value, ast.Name)
                    and node.value.value.id in {"store", "tenant_store"}
                    and node.attr not in _AGGREGATE_ATTRS
                ):
                    offenders.append(
                        f"{path.relative_to(APP.parent)}:{node.lineno} views.{node.attr}"
                    )
    assert offenders == [], offenders
