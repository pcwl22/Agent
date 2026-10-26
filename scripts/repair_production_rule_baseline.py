"""Dry-run or repair the signed production PostgreSQL rule baseline."""
from __future__ import annotations

import argparse
import json

from app.agent import ContractReviewAgent
from app.config import settings
from app.postgres_store import PostgresStore
from app.services.rule_baseline_repair import (
    RuleBaselineRepairError,
    prepare_rule_baseline_repair,
    repair_rule_baseline,
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="atomically activate the signed baseline")
    parser.add_argument("--if-needed", action="store_true", help="accept an already verified baseline without changing it")
    parser.add_argument("--expected-rule-count", type=int, default=40)
    parser.add_argument("--message", default="生产规则库初始化基线")
    args = parser.parse_args()

    if not settings.is_production:
        parser.error("APP_ENVIRONMENT must be production")
    if not settings.database_url:
        parser.error("DATABASE_URL is required")
    settings.validate_security()

    store = PostgresStore(
        settings.database_url,
        pool_min_size=settings.database_pool_min_size,
        pool_max_size=settings.database_pool_max_size,
        pool_timeout=settings.database_pool_timeout,
    )
    try:
        plan = prepare_rule_baseline_repair(
            ContractReviewAgent(),
            store,
            config=settings,
            expected_rule_count=args.expected_rule_count,
            message=args.message,
        )
        if not args.apply:
            print(json.dumps(plan.public_summary(), ensure_ascii=False, indent=2))
            return 0
        if args.if_needed and not plan.repair_required:
            chain = store.views.audit.verify_audit_chain()
            if not chain.get("valid"):
                raise RuleBaselineRepairError("existing baseline audit chain verification failed")
            print(json.dumps({"mode": "already-initialized", "revision": plan.current_revision,
                              "active_version_id": plan.current_active_version_id,
                              "artifact_status": plan.current_artifact_status,
                              "rule_count": plan.current_rule_count, "audit_chain_valid": True},
                             ensure_ascii=False, indent=2))
            return 0
        result = repair_rule_baseline(plan, store, config=settings)
        print(json.dumps(result.public_summary(), ensure_ascii=False, indent=2))
        return 0
    except RuleBaselineRepairError as exc:
        parser.exit(2, f"规则基线修复失败: {exc}\n")
    finally:
        store.close()


if __name__ == "__main__":
    raise SystemExit(main())
