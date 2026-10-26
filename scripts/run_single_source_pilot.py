"""Opt-in one-original presentation; reuse the gated fixed-cohort journal runner."""

import argparse
import json
from pathlib import Path

from app.verification import single_source
from app.verification.provider import ProviderConfig
from eval.contract_nli.analyze_durable import require
from scripts import run_flat_citation_pilot as pilot


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("prepare", "execute", "audit"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--source", type=Path, default=pilot.SOURCE)
    parser.add_argument("--env-file", type=Path, default=Path(".env"))
    parser.add_argument("--audit-output", type=Path)
    parser.add_argument("--model", choices=pilot.SINGLE_MODELS, default="grok-4.3")
    args = parser.parse_args()
    if args.phase == "audit":
        require(args.audit_output is not None, "audit output required")
        require(
            pilot.protocol_for(pilot.validate(args.output)) is single_source,
            "not a single source batch",
        )
        result = pilot.audit(args.output, args.audit_output)
    else:
        profile = ProviderConfig.from_env(args.env_file, model=args.model, site=2)
        if args.phase == "prepare":
            plan = pilot.prepare(
                args.output, args.source, profile, source_protocol=single_source.VERSION
            )
            result = {
                "prepared": True,
                "source_protocol": single_source.VERSION,
                "max_calls": plan["config"]["max_calls"],
                "api_calls": 0,
            }
        else:
            require(
                pilot.protocol_for(pilot.validate(args.output)) is single_source,
                "not a single source batch",
            )
            result = pilot.execute(args.output, profile)
    print(json.dumps(result, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
