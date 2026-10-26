"""Fixed three-document/six-hypothesis numbered-source development baseline."""

import argparse
import json
from pathlib import Path

from app.verification import numbered_source, short_cohort
from app.verification.provider import ProviderConfig
from eval.contract_nli.analyze_durable import require
from scripts import run_flat_citation_pilot as pilot

SELECTION = Path(
    "artifacts/verification/numbered-source-pilot-20261012/next-short-cohort-plan.json"
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("prepare", "execute", "audit"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--source", type=Path, default=pilot.SOURCE)
    parser.add_argument("--selection", type=Path, default=SELECTION)
    parser.add_argument("--env-file", type=Path, default=Path(".env"))
    parser.add_argument("--audit-output", type=Path)
    args = parser.parse_args()
    if args.phase != "prepare":
        require(
            pilot.validate(args.output).get("cohort_protocol") == short_cohort.VERSION,
            "not a short numbered baseline",
        )
    if args.phase == "audit":
        require(args.audit_output is not None, "audit output required")
        result = pilot.audit(args.output, args.audit_output)
    else:
        profile = ProviderConfig.from_env(args.env_file, model="glm-5.3", site=2)
        if args.phase == "prepare":
            plan = pilot.prepare(
                args.output,
                args.source,
                profile,
                source_protocol=numbered_source.VERSION,
                request_timeout=120,
                max_output_tokens=8192,
                short_cohort_record=args.selection,
            )
            result = {
                "prepared": True,
                "public_cases": 6,
                "max_calls": plan["config"]["max_calls"],
                "api_calls": 0,
            }
        else:
            result = pilot.execute(args.output, profile)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
