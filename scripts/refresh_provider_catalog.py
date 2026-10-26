"""Single-pass model metadata refresh; no completions, retries or redirects."""

import argparse
import hashlib
import json
import re
import shutil
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener

from dotenv import dotenv_values

from app.verification.baseline import digest, unique_json
from app.verification.durable_runner import atomic_json
from app.verification.provider import NoRedirect, ProviderConfig
from app.verification.request_journal import writer_lock

LIMIT = 512 * 1024
VERSION = "provider-catalog/v1"


def identity(provider):
    return {
        "site": provider.site,
        "endpoint": provider.endpoint.removesuffix("chat/completions") + "models",
    }


def source_hashes():
    return {
        name: digest(Path(name))
        for name in (
            "scripts/refresh_provider_catalog.py",
            "app/verification/provider.py",
            "app/verification/baseline.py",
            "app/verification/durable_runner.py",
            "app/verification/request_journal.py",
        )
    }


def prepare(root, providers):
    root.mkdir(parents=True, exist_ok=False)
    plan = {
        "schema_version": VERSION,
        "prepared_at_utc": datetime.now(timezone.utc).isoformat(),
        "order": [identity(p) for p in providers],
        "timeout": 20,
        "max_response_bytes": LIMIT,
        "sources": source_hashes(),
        "stop_policy": "One GET per configured site; no retry/fallback endpoint. First 429 or credential echo stops remaining catalog requests. No inference requests.",
        "candidate_priority": [
            [2, "grok-4.3"],
            [1, "ministral-14b-latest"],
            [2, "space-bunny"],
        ],
        "selection_rule": "First listed candidate present in a successful fresh catalog. Freeze one independent inference probe; never change candidate after an inference error. Site5 excluded from inference in this step due prior 429.",
        "limitations": "Directory membership does not prove inference access, capacity, upstream identity or stability; socket timeout is not a total deadline.",
    }
    for name in plan["sources"]:
        target = root / "code" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(name, target)
    atomic_json(root / "plan.json", plan)
    atomic_json(
        root / "prepared.json",
        {"plan_sha256": digest(root / "plan.json"), "inference_calls": 0},
    )
    return plan


def fetch(provider, *, private_values=(), opener=None):
    result = {**identity(provider), "models": [], "error_code": None, "status": "error"}
    request = Request(
        result["endpoint"],
        headers={
            "Authorization": f"Bearer {provider.api_key}",
            "Accept": "application/json",
            "User-Agent": "ContractEvidence-ModelDiscovery/1.0",
        },
    )
    started = time.monotonic()
    try:
        with (opener or build_opener(NoRedirect())).open(
            request, timeout=20
        ) as response:
            raw = response.read(LIMIT + 1)
        if len(raw) > LIMIT:
            result["error_code"] = "RESPONSE_TOO_LARGE"
            return result
        text = raw.decode("utf-8")
        data = json.loads(text, object_pairs_hook=unique_json)
        # Check decoded strings too, including JSON Unicode escapes of a credential.
        if any(
            v in text or v in json.dumps(data, ensure_ascii=False)
            for v in (provider.api_key, *private_values)
            if v
        ):
            result["error_code"] = "CREDENTIAL_ECHO"
            return result
        entries = data["data"]
        if not isinstance(entries, list) or len(entries) > 4096:
            raise ValueError("invalid model list")
        ids = []
        for entry in entries:
            name = entry["id"]
            if (
                not isinstance(name, str)
                or not name
                or len(name) > 512
                or any(ord(c) < 32 for c in name)
            ):
                raise ValueError("invalid model ID")
            ids.append(name)
        result.update(
            status="ok",
            models=sorted(set(ids)),
            response_sha256=hashlib.sha256(raw).hexdigest(),
        )
    except HTTPError as exc:
        result["error_code"] = f"HTTP_{exc.code}"
        exc.close()
    except TimeoutError:
        result["error_code"] = "TIMEOUT"
    except (URLError, OSError):
        result["error_code"] = "CONNECTION_ERROR"
    except (ValueError, KeyError, TypeError, UnicodeError):
        result["error_code"] = "INVALID_CATALOG"
    finally:
        result["latency_seconds"] = round(time.monotonic() - started, 3)
    return result


def execute(root, providers, fetcher=fetch):
    plan = json.loads((root / "plan.json").read_text(encoding="utf-8"))
    prepared = json.loads((root / "prepared.json").read_text(encoding="utf-8"))
    if (
        digest(root / "plan.json") != prepared["plan_sha256"]
        or source_hashes() != plan["sources"]
    ):
        raise ValueError("frozen catalog plan/source changed")
    if [identity(p) for p in providers] != plan["order"] or any(
        digest(root / "code" / name) != sha for name, sha in plan["sources"].items()
    ):
        raise ValueError("provider/source snapshot changed")
    with writer_lock(root / "writer.lock"):
        if (root / "collection.json").exists():
            raise ValueError("catalog collection cannot be rerun")
        results = []
        state, reason = "running", None
        try:
            for provider in providers:
                # Save intent before dispatch. An interruption cannot silently retry it.
                atomic_json(
                    root / "collection.json",
                    {
                        "status": "running",
                        "active_site": provider.site,
                        "recorded_sites": len(results),
                    },
                )
                print(
                    json.dumps({"site": provider.site, "phase": "catalog_request"}),
                    flush=True,
                )
                result = fetcher(
                    provider, private_values=[p.api_key for p in providers]
                )
                results.append(result)
                atomic_json(root / "catalog.json", results)
                print(
                    json.dumps(
                        {
                            "site": provider.site,
                            "status": result["status"],
                            "model_count": len(result["models"]),
                            "error_code": result["error_code"],
                        }
                    ),
                    flush=True,
                )
                if result["error_code"] in {"HTTP_429", "CREDENTIAL_ECHO"}:
                    state, reason = "stopped", result["error_code"]
                    break
            if state == "running":
                state = "finished"
        except BaseException:
            state, reason = "interrupted", "EXECUTION_INTERRUPTED"
            raise
        finally:
            record = {
                "status": state,
                "reason": reason,
                "metadata_requests_started": len(results) + int(state == "interrupted"),
                "recorded_sites": len(results),
                "unrecorded_sites": [p.site for p in providers[len(results) :]],
                "inference_calls": 0,
                "plan_sha256": prepared["plan_sha256"],
            }
            atomic_json(root / "collection.json", record)
    return record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--env-file", default=Path(".env"), type=Path)
    parser.add_argument("--prepare", action="store_true")
    args = parser.parse_args()
    values = dotenv_values(args.env_file)
    sites = sorted(
        int(m[1])
        for k, v in values.items()
        if v
        and (m := re.fullmatch(r"网站(\d+)_API_URL", k))
        and values.get(f"网站{m[1]}_API_KEY")
    )
    providers = [
        ProviderConfig.from_env(args.env_file, site=s, model="catalog-only")
        for s in sites
    ]
    if not providers:
        raise ValueError("no configured sites")
    if args.prepare:
        plan = prepare(args.output, providers)
        print(
            json.dumps(
                {
                    "planned_metadata_gets": len(plan["order"]),
                    "plan_sha256": digest(args.output / "plan.json"),
                    "inference_calls": 0,
                }
            )
        )
        return 0
    record = execute(args.output, providers)
    return 0 if record["status"] == "finished" else 2


if __name__ == "__main__":
    raise SystemExit(main())
