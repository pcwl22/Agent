"""Tenant provisioning input contract."""
from __future__ import annotations

import pytest

from scripts.provision_tenant import normalize_tenant_id


@pytest.mark.parametrize("value", ["tenant-a", "tenant_2", "tenant.example", "A1"])
def test_normalize_tenant_id_accepts_stable_identifiers(value):
    assert normalize_tenant_id(f" {value} ") == value


@pytest.mark.parametrize("value", ["", "../tenant", "tenant/a", "租户", "a" * 65])
def test_normalize_tenant_id_rejects_unsafe_identifiers(value):
    with pytest.raises(ValueError, match="tenant_id"):
        normalize_tenant_id(value)
