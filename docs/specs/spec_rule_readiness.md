# Tenant rule readiness specification

## Problem

A successful database connection is not sufficient for a contract-review
service to be ready.  A newly migrated PostgreSQL database may not yet contain
the tenant runtime rule snapshot, and an empty snapshot cannot produce rule
findings even though the old `/health` response reported `status=ok`.

## Required behaviour

1. Reading `/health` is read-only. In production it reports degraded until a
   signed persistent baseline exists; it never initializes state from packaged YAML.
2. Development may initialize missing state as an atomic create with revision
   `1`; concurrent initializers must read and use the winning state.
3. An existing persistent snapshot remains authoritative.  In particular, an
   explicitly empty snapshot is not silently replaced from disk.
4. Health reports `rule_count` and `rules_ready`.  `status` is `ok` only when
   at least one effective runtime rule is available; otherwise it is
   `degraded`.
5. Runtime state identity is tenant-local.  PostgreSQL uniqueness for a rule
   scope is `(tenant_id, scope)`, so every tenant can own its `default` scope.

## Verification

- Unit tests cover first-read initialization and explicit empty-state
  degradation.
- PostgreSQL migration tests verify two tenants can persist the same scope.
- The existing rule-management and tenant-isolation suites remain green.
