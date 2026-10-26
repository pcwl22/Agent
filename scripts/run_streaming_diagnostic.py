"""Two-call GLM streaming diagnostic; unchanged prompt/source/local schema."""

import argparse
import json
from pathlib import Path

from app.verification import (
    numbered_source,
    single_stream,
    single_stream_json,
    single_stream_low,
)
from app.verification.provider import ProviderConfig
from eval.contract_nli.analyze_durable import require
from scripts import run_flat_citation_pilot as pilot


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("prepare", "execute", "audit"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--source", type=Path, default=pilot.SOURCE)
    parser.add_argument(
        "--source-view", choices=("single", "numbered"), default="single"
    )
    parser.add_argument("--env-file", type=Path, default=Path(".env"))
    parser.add_argument("--audit-output", type=Path)
    parser.add_argument(
        "--prompt-version", choices=("original", "json-only"), default="original"
    )
    parser.add_argument("--request-timeout", type=int, choices=(60, 120), default=60)
    parser.add_argument(
        "--max-output-tokens", type=int, choices=(4096, 8192), default=4096
    )
    parser.add_argument(
        "--reasoning-effort",
        choices=("provider-default", "low"),
        default="provider-default",
    )
    args = parser.parse_args()
    protocol = (
        single_stream_json if args.prompt_version == "json-only" else single_stream
    )
    if args.phase == "audit":
        require(args.audit_output is not None, "audit output required")
        require(
            pilot.protocol_for(pilot.validate(args.output)) in pilot.STREAM_PROTOCOLS,
            "not a stream diagnostic",
        )
        result = pilot.audit(args.output, args.audit_output)
    else:
        require(
            args.reasoning_effort != "low"
            or args.prompt_version == "json-only"
            and args.request_timeout == 120,
            "low effort requires JSON-only and explicit120 budget",
        )
        if args.reasoning_effort == "low":
            protocol = single_stream_low
        require(
            args.source_view != "numbered"
            or protocol is single_stream_low
            and args.request_timeout == 120
            and args.max_output_tokens == 8192,
            "numbered source requires JSON-only low/120/8192",
        )
        if args.source_view == "numbered":
            protocol = numbered_source
        require(
            args.max_output_tokens == 4096
            or protocol in pilot.LOW_PROTOCOLS
            and args.request_timeout == 120,
            "8192-output requires low streaming and120 budget",
        )
        profile = ProviderConfig.from_env(args.env_file, model="glm-5.3", site=2)
        if args.phase == "prepare":
            plan = pilot.prepare(
                args.output,
                args.source,
                profile,
                source_protocol=protocol.VERSION,
                request_timeout=args.request_timeout,
                max_output_tokens=args.max_output_tokens,
            )
            result = {
                "prepared": True,
                "model": "glm-5.3",
                "max_calls": plan["config"]["max_calls"],
                "api_calls": 0,
            }
        else:
            plan = pilot.validate(args.output)
            require(
                pilot.protocol_for(plan) is protocol,
                "selected prompt differs from frozen stream protocol",
            )
            require(
                plan["config"]["request_timeout"] == args.request_timeout,
                "selected timeout differs from frozen stream budget",
            )
            require(
                plan["config"]["max_output_tokens"] == args.max_output_tokens,
                "selected output limit differs from frozen stream budget",
            )
            result = pilot.execute(args.output, profile)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
