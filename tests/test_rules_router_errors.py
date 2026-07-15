from fastapi import HTTPException
import pytest

from app.routers import rules as rules_router
from app.services.exceptions import ConflictError


def test_list_rules_maps_runtime_artifact_conflict_to_http_409(monkeypatch):
    def fail_sync(_agent, _store):
        raise ConflictError("激活规则 artifact 验证失败")

    monkeypatch.setattr(rules_router.rule_service, "list_rules", fail_sync)

    with pytest.raises(HTTPException) as exc_info:
        rules_router.list_rules(agent=object(), store=object())

    assert exc_info.value.status_code == 409
    assert exc_info.value.detail == "激活规则 artifact 验证失败"
