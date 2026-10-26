"""Guards the dependency direction documented in docs/spec_layered_decoupling.md.

The API layer talks HTTP, the service layer orchestrates use cases, and neither
may reach around the ports into a concrete adapter. These checks are static: they
parse imports and fail with the offending module path, so a violation is obvious
in code review and CI.
"""
from __future__ import annotations

import ast
import pathlib

APP = pathlib.Path(__file__).resolve().parents[1] / "app"


def _imported_modules(path: pathlib.Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            modules.add(node.module)
    return modules


def _violations(package: str, forbidden: tuple[str, ...]) -> list[str]:
    found: list[str] = []
    for path in sorted((APP / package).glob("*.py")):
        for module in sorted(_imported_modules(path)):
            if module == forbidden or module.startswith(tuple(f + "." for f in forbidden)):
                found.append(f"{path.relative_to(APP.parent)} -> {module}")
    return found


def test_services_do_not_import_the_http_layer():
    assert _violations("services", ("fastapi", "starlette", "app.api_helpers")) == []


def test_services_do_not_import_concrete_adapters():
    assert _violations("services", ("app.postgres_store", "app.storage")) == []


def test_routers_do_not_import_concrete_adapters():
    assert _violations("routers", ("app.postgres_store", "app.storage")) == []


def test_ports_do_not_import_adapters_or_http():
    assert _violations("ports", ("app.postgres_store", "app.storage", "fastapi", "starlette")) == []
