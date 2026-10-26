"""Read an isolated direct-provider profile without sending any requests."""

import argparse
import json
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import dotenv_values

from app.verification.provider import ProviderConfig


def load(path):
    # Deliberately ignore process and production .env variables for this profile.
    values = dotenv_values(path, interpolate=False) if path.exists() else {}
    missing = [
        name
        for name in ("LLM_BASE_URL", "LLM_MODEL", "LLM_API_KEY")
        if not (values.get(name) or "").strip()
    ]
    if missing:
        return None, {
            "configuration_complete": False,
            "missing": missing,
            "api_calls": 0,
        }
    base, model, key = (
        values[name].strip() for name in ("LLM_BASE_URL", "LLM_MODEL", "LLM_API_KEY")
    )
    try:
        parsed = urlsplit(base)
        valid = (
            parsed.scheme == "https"
            and bool(parsed.hostname)
            and not any(
                (parsed.username, parsed.password, parsed.query, parsed.fragment)
            )
        )
    except ValueError:
        valid = False
    if (
        not valid
        or key in base
        or key in model
        or any("${" in v for v in (base, model, key))
    ):
        return None, {
            "configuration_complete": False,
            "error_code": "INVALID_DIRECT_PROFILE",
            "api_calls": 0,
        }
    config = ProviderConfig(base.rstrip("/") + "/chat/completions", model, key)
    return config, {
        "configuration_complete": True,
        "provider": config.public(),
        "api_calls": 0,
        "inference_verified": False,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", type=Path, default=Path(".env.direct"))
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    _, result = load(args.env_file)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))
    return 0 if result["configuration_complete"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
