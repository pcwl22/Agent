"""Run input-only Agent or fixed retrieval experiments with shared artifacts."""

import argparse
import json
from functools import partial
from pathlib import Path

from app.verification.agent import AgentConfig, execute_agent, execution_profile
from app.verification.baseline import RunConfig, run
from app.verification.provider import ChatProvider, ProviderConfig
from app.verification.tools import ToolLimits


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--env-file", type=Path, default=Path(".env"))
    parser.add_argument("--site", type=int, required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--mode", choices=["agent", "fixed"], required=True)
    parser.add_argument(
        "--policy",
        choices=["v2", "v3", "v4"],
        default="v2",
        help="Agent control policy (v3/v4 experimental); fixed mode always retains v2",
    )
    parser.add_argument("--documents", type=int)
    parser.add_argument("--cases", type=int)
    parser.add_argument("--max-steps", type=int, default=8)
    parser.add_argument("--max-case-calls", type=int, default=10)
    parser.add_argument("--max-case-seconds", type=float, default=240)
    parser.add_argument("--max-case-tokens", type=int, default=400000)
    parser.add_argument("--max-tool-calls", type=int, default=16)
    parser.add_argument("--max-source-characters", type=int, default=40000)
    parser.add_argument("--max-calls", type=int, default=40)
    parser.add_argument("--max-seconds", type=float, default=900)
    parser.add_argument("--request-timeout", type=float, default=60)
    parser.add_argument("--min-request-interval", type=float, default=6)
    parser.add_argument("--max-output-tokens", type=int, default=2048)
    args = parser.parse_args()
    policy = args.policy if args.mode == "agent" else "v2"
    settings = AgentConfig(
        max_steps=args.max_steps,
        max_model_calls=args.max_case_calls,
        max_seconds=args.max_case_seconds,
        max_reserved_tokens=args.max_case_tokens,
        tools=ToolLimits(
            max_calls=args.max_tool_calls,
            max_returned_characters=args.max_source_characters,
        ),
    )
    config = RunConfig(
        concurrency=1,
        max_calls=args.max_calls,
        max_seconds=args.max_seconds,
        request_timeout=args.request_timeout,
        min_request_interval=args.min_request_interval,
        max_rate_limit_events=1,
        max_output_tokens=args.max_output_tokens,
    )
    provider = ProviderConfig.from_env(args.env_file, site=args.site, model=args.model)
    manifest = run(
        args.inputs,
        args.output,
        provider=ChatProvider(provider),
        public_provider=provider.public(),
        config=config,
        document_limit=args.documents,
        case_limit=args.cases,
        task_executor=partial(
            execute_agent, settings=settings, mode=args.mode, policy=policy
        ),
        execution_profile=execution_profile(args.mode, settings, policy=policy),
    )
    print(
        json.dumps(
            {
                "cases": manifest["cases"],
                "calls": manifest["calls"],
                "outcome": manifest["outcome"],
                "output": str(args.output),
            }
        )
    )
    return 2 if manifest["outcome"] == "failed" else 0


if __name__ == "__main__":
    raise SystemExit(main())
