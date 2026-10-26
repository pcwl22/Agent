"""Live smoke probes against explicitly configured website model catalogs.

Only synthetic public text is sent. Results describe this run, not model identity,
context limits, benchmark quality, billing, or production reliability.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import secrets
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from dotenv import dotenv_values


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def endpoint_for(base: str) -> str:
    parsed = urlsplit(base)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("invalid HTTPS base URL")
    base = base.rstrip("/")
    return base + (
        "/chat/completions"
        if parsed.path.rstrip("/").endswith("/v1")
        else "/v1/chat/completions"
    )


def make_probes() -> dict:
    nonce = secrets.token_hex(8)
    short_expected = {"nonce": nonce, "sum": 42, "evidence_span_ids": [7]}
    short = [
        {
            "role": "system",
            "content": "Return only a JSON object. Follow the requested fields exactly.",
        },
        {
            "role": "user",
            "content": f'Return nonce="{nonce}", sum=19+23, and evidence_span_ids=[7]. No other fields.',
        },
    ]
    # Each unique record is approximately 100 characters. Targets sit at the
    # beginning, middle and end. No token-count/context-limit claim is made.
    lines = [
        f"Record {i:04d}: Entity D{i:04d} must archive invoice batch {i + 1000} for routine internal accounting only."
        for i in range(650)
    ]
    targets = [
        (3, "ALPHA", secrets.token_hex(6)),
        (325, "BETA", secrets.token_hex(6)),
        (646, "GAMMA", secrets.token_hex(6)),
    ]
    expected = {}
    for index, name, value in targets:
        lines[index] = (
            f"Record {index:04d}: The verification code for project {name} is {value}."
        )
        expected[name] = {"code": value, "record_id": index}
    document = "\n".join(lines)
    long_messages = [
        {
            "role": "system",
            "content": "Extract facts from the supplied document. Return only the requested JSON object, without commentary.",
        },
        {
            "role": "user",
            "content": document
            + "\n\nReturn ALPHA, BETA, GAMMA as object keys. Each value must contain exactly code (string) and record_id (integer), using the record containing that project verification code.",
        },
    ]
    return {
        "short": {"messages": short, "expected": short_expected},
        "long": {
            "messages": long_messages,
            "expected": expected,
            "document_characters": len(document),
        },
    }


def exact_json(content: str, expected: dict) -> tuple[bool, bool]:
    def reject_constant(_value):
        raise ValueError("non-JSON numeric constant")

    def pairs(items):
        output = {}
        for key, value in items:
            if key in output:
                raise ValueError("duplicate key")
            output[key] = value
        return output

    try:
        value = json.loads(
            content, object_pairs_hook=pairs, parse_constant=reject_constant
        )
    except (ValueError, TypeError):
        return False, False
    # Serialization preserves distinctions such as true vs 1 and 7.0 vs 7.
    return isinstance(value, dict), json.dumps(value, sort_keys=True) == json.dumps(
        expected, sort_keys=True
    )


def probe(endpoint, key, model, task, *, json_mode, timeout):
    body = {
        "model": model,
        "messages": task["messages"],
        "temperature": 0,
        "max_tokens": 4096,
        "stream": False,
    }
    if json_mode:
        body["response_format"] = {"type": "json_object"}
    raw_request = json.dumps(body, ensure_ascii=False).encode("utf-8")
    result = {
        "json_mode_requested": json_mode,
        "request_bytes": len(raw_request),
        "messages_sha256": hashlib.sha256(
            json.dumps(task["messages"], ensure_ascii=False).encode()
        ).hexdigest(),
        "passed": False,
        "usage": None,
    }
    started = time.monotonic()
    try:
        request = Request(
            endpoint,
            data=raw_request,
            headers={
                "Authorization": "Bearer " + key,
                "Content-Type": "application/json",
                "Accept": "application/json",
                "User-Agent": "ContractEvidence-ModelDiscovery/1.0",
            },
            method="POST",
        )
        with build_opener(NoRedirect()).open(request, timeout=timeout) as response:
            result["http_status"] = response.status
            raw = response.read(2 * 1024 * 1024 + 1)
            if len(raw) > 2 * 1024 * 1024:
                result["error"] = "RESPONSE_TOO_LARGE"
                return result
        data = json.loads(raw)
        choice = data["choices"][0]
        content = choice["message"].get("content")
        result["returned_model"] = (
            data.get("model") if isinstance(data.get("model"), str) else None
        )
        result["finish_reason"] = choice.get("finish_reason")
        # Copy numeric usage only; do not persist server error messages/reasoning.
        usage = data.get("usage")
        if isinstance(usage, dict):
            result["usage"] = {
                name: usage[name]
                for name in ("prompt_tokens", "completion_tokens", "total_tokens")
                if type(usage.get(name)) is int and usage[name] >= 0
            }
        if not isinstance(content, str):
            result["error"] = "NO_TEXT_CONTENT"
            return result
        # Only synthetic tasks are submitted. Still redact a credential should a
        # gateway accidentally echo its authorization into a successful response.
        result["content"] = content.replace(key, "[REDACTED]")
        valid, matched = exact_json(content, task["expected"])
        result.update(json_object_valid=valid, exact_match=matched)
        result["passed"] = matched and result["finish_reason"] == "stop"
        if not result["passed"]:
            result["error"] = (
                "OUTPUT_INCOMPLETE"
                if result["finish_reason"] != "stop"
                else "ANSWER_MISMATCH"
                if valid
                else "INVALID_JSON"
            )
    except HTTPError as exc:
        result.update(http_status=exc.code, error=f"HTTP_{exc.code}")
        exc.close()
    except TimeoutError:
        result["error"] = "TIMEOUT"
    except (URLError, OSError):
        result["error"] = "CONNECTION_ERROR"
    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
        result["error"] = "INVALID_PROVIDER_RESPONSE"
    finally:
        result["latency_seconds"] = round(time.monotonic() - started, 3)
    return result


def verify_one(site, model, base, key, probes, timeout):
    endpoint = endpoint_for(base)
    row = {
        "site": site,
        "model": model,
        "endpoint": endpoint,
        "checked_at": datetime.now(timezone.utc).isoformat(),
    }
    row["short_json"] = probe(
        endpoint, key, model, probes["short"], json_mode=True, timeout=timeout
    )
    if row["short_json"]["passed"]:
        row["long_json"] = probe(
            endpoint, key, model, probes["long"], json_mode=True, timeout=timeout
        )
    elif row["short_json"].get("http_status") not in {401, 402, 403, 404, 429}:
        # Isolate response_format compatibility from general chat availability.
        row["short_without_json_mode"] = probe(
            endpoint, key, model, probes["short"], json_mode=False, timeout=timeout
        )
    row["integration_candidate"] = row["short_json"]["passed"] and row.get(
        "long_json", {}
    ).get("passed", False)
    return row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--env-file", type=Path, default=Path(".env"))
    parser.add_argument("--timeout", type=float, default=60)
    parser.add_argument("--concurrency", type=int, default=3)
    parser.add_argument(
        "--sites", type=int, nargs="+", help="Default: all sites in the catalog"
    )
    parser.add_argument("--exclude-model", action="append", default=[])
    args = parser.parse_args()
    if not 1 <= args.concurrency <= 4 or not 0 < args.timeout <= 120:
        parser.error("concurrency must be 1..4 and timeout 0..120 seconds")
    catalog = json.loads(args.catalog.read_text(encoding="utf-8"))
    values = dotenv_values(args.env_file)
    probes = make_probes()
    jobs, skipped = [], []
    for site in catalog:
        if args.sites is not None and site["site"] not in args.sites:
            continue
        prefix = f"网站{site['site']}"
        base = (values.get(prefix + "_API_URL") or "").strip()
        key = (values.get(prefix + "_API_KEY") or "").strip()
        if not key:
            skipped.append({"site": site["site"], "reason": "MISSING_KEY"})
            continue
        endpoint_for(base)
        if urlsplit(base).hostname != site["host"]:
            raise ValueError(
                "configured host differs from catalog; refresh catalog first"
            )
        for model in sorted(set(site["models"])):
            if model in args.exclude_model:
                skipped.append(
                    {
                        "site": site["site"],
                        "model": model,
                        "reason": "EXPLICITLY_EXCLUDED",
                    }
                )
                continue
            jobs.append((site["site"], model, base, key))
    args.output.mkdir(parents=True, exist_ok=False)
    (args.output / "probe_script.py").write_bytes(Path(__file__).read_bytes())
    (args.output / "probes.json").write_text(
        json.dumps(probes, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    manifest = {
        "started_at": datetime.now(timezone.utc).isoformat(),
        "status": "running",
        "model_count": len(jobs),
        "max_calls": 2 * len(jobs),
        "timeout": args.timeout,
        "concurrency": args.concurrency,
        "max_output_tokens": 4096,
        "skipped": skipped,
        "catalog_sha256": hashlib.sha256(args.catalog.read_bytes()).hexdigest(),
        "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "notes": "Single observation per probe. Synthetic extraction only; not a context limit, identity verification, billing estimate, legal benchmark, or reliability measurement. Socket timeout is not a hard wall-clock deadline.",
    }
    (args.output / "manifest.json").write_text(
        json.dumps(manifest, indent=2), encoding="utf-8"
    )
    rows = []
    with (
        (args.output / "results.jsonl").open("w", encoding="utf-8") as output,
        ThreadPoolExecutor(max_workers=args.concurrency) as pool,
    ):
        futures = [pool.submit(verify_one, *job, probes, args.timeout) for job in jobs]
        for future in as_completed(futures):
            row = future.result()
            rows.append(row)
            output.write(json.dumps(row, ensure_ascii=False) + "\n")
            output.flush()
            print(
                json.dumps(
                    {
                        "site": row["site"],
                        "model": row["model"],
                        "candidate": row["integration_candidate"],
                        "probes": {
                            name: {
                                k: value.get(k)
                                for k in ("passed", "error", "latency_seconds")
                            }
                            for name, value in row.items()
                            if name
                            in {
                                "short_json",
                                "long_json",
                                "short_without_json_mode",
                            }
                        },
                    }
                ),
                flush=True,
            )
    manifest.update(
        status="finished",
        finished_at=datetime.now(timezone.utc).isoformat(),
        candidates=sum(row["integration_candidate"] for row in rows),
    )
    (args.output / "manifest.json").write_text(
        json.dumps(manifest, indent=2), encoding="utf-8"
    )
    (args.output / "results.json").write_text(
        json.dumps(
            sorted(rows, key=lambda row: (row["site"], row["model"])),
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
