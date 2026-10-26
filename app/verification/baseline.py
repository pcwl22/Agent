"""Budgeted full-text baseline runner. Reads inputs only; never imports evaluator code."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import subprocess
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from importlib import metadata
from pathlib import Path
from threading import Event, Lock

from pydantic import ValidationError

from app.verification.models import VerificationDecision, VerificationInput
from app.verification.prompt import VERSION, messages, prompt_hash
from app.verification.provider import ChatProvider, ProviderConfig, ProviderError

ROOT = Path(__file__).resolve().parents[2]


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def unique_json(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def read_inputs(path: Path) -> list[VerificationInput]:
    result = []
    seen = set()
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            if not line.strip():
                continue
            task = VerificationInput.model_validate(
                json.loads(line, object_pairs_hook=unique_json)
            )
            if task.case_id in seen:
                raise ValueError("duplicate input case ID")
            seen.add(task.case_id)
            result.append(task)
    if not result:
        raise ValueError("empty input cohort")
    return result


@dataclass(frozen=True)
class RunConfig:
    concurrency: int = 4
    max_attempts: int = 2
    request_timeout: float = 90
    max_output_tokens: int = 1200
    context_token_limit: int = 131072
    max_reserved_tokens: int = 50_000_000
    max_calls: int = 1200
    max_seconds: float = 3600
    min_request_interval: float = 0
    rate_limit_cooldown: float = 30
    max_rate_limit_events: int = 2

    def validate(self):
        if not all(
            math.isfinite(value)
            for value in (
                self.request_timeout,
                self.max_seconds,
                self.min_request_interval,
                self.rate_limit_cooldown,
            )
        ):
            raise ValueError("timeouts must be finite")
        if not 1 <= self.concurrency <= 32 or not 1 <= self.max_attempts <= 3:
            raise ValueError("concurrency must be 1..32 and attempts 1..3")
        if (
            min(
                self.request_timeout,
                self.max_seconds,
                self.max_calls,
                self.max_reserved_tokens,
                self.max_output_tokens,
                self.context_token_limit,
            )
            <= 0
        ):
            raise ValueError("all budgets must be positive")
        if (
            self.min_request_interval < 0
            or self.rate_limit_cooldown < 0
            or self.max_rate_limit_events < 1
        ):
            raise ValueError(
                "request intervals must be nonnegative and rate-limit event budget positive"
            )


class Budget:
    def __init__(self, config: RunConfig):
        self.config = config
        self.started = time.monotonic()
        self.calls = self.reserved = 0
        self.lock = Lock()
        self.abort_code = ""
        self.stopped = Event()
        self.next_request_at = self.started
        self.cooldown_until = self.started
        self.rate_limit_events = 0

    def reserve(
        self, tokens: int, *, deadline: float | None = None
    ) -> tuple[bool, str]:
        while True:
            with self.lock:
                now = time.monotonic()
                if self.abort_code:
                    return False, self.abort_code
                remaining = self.config.max_seconds - (now - self.started)
                if remaining <= 0:
                    return False, "RUN_DEADLINE"
                if deadline is not None:
                    if now >= deadline:
                        return False, "CASE_DEADLINE"
                    remaining = min(remaining, deadline - now)
                if (
                    self.calls >= self.config.max_calls
                    or self.reserved + tokens > self.config.max_reserved_tokens
                ):
                    return False, "RUN_BUDGET_EXCEEDED"
                delay = max(self.next_request_at, self.cooldown_until) - now
                if delay <= 0:
                    self.calls += 1
                    self.reserved += tokens
                    self.next_request_at = now + self.config.min_request_interval
                    return True, ""
                delay = min(delay, remaining)
            # Shared gate: queued cases and retries observe the same cooldown.
            # Abort wakes all waiting workers; waiting never spends call budget.
            self.stopped.wait(delay)

    def rate_limited(self, retry_after: float | None):
        with self.lock:
            self.rate_limit_events += 1
            if self.rate_limit_events >= self.config.max_rate_limit_events:
                if not self.abort_code:
                    self.abort_code = "RATE_LIMIT_CIRCUIT_OPEN"
                self.stopped.set()
            else:
                cooldown = max(self.config.rate_limit_cooldown, retry_after or 0)
                self.cooldown_until = max(
                    self.cooldown_until, time.monotonic() + cooldown
                )

    def abort(self, code: str):
        with self.lock:
            if not self.abort_code:
                self.abort_code = code
            self.stopped.set()


def failed(task: VerificationInput, code: str) -> VerificationDecision:
    return VerificationDecision(case_id=task.case_id, status="failed", reason=code)


def execute_task(
    task: VerificationInput, provider, config: RunConfig, budget: Budget
) -> dict:
    started = time.monotonic()
    prompt = messages(task)
    # Conservative preflight, NOT an exact provider tokenizer. Never shorten the original contract.
    estimate = len(json.dumps(prompt, ensure_ascii=False).encode("utf-8")) + 512
    attempts = []
    decision = failed(task, "NOT_ATTEMPTED")
    if estimate + config.max_output_tokens > config.context_token_limit:
        decision = failed(task, "CONTEXT_PREFLIGHT_EXCEEDED")
    else:
        for attempt in range(1, config.max_attempts + 1):
            allowed, code = budget.reserve(estimate + config.max_output_tokens)
            if not allowed:
                decision = failed(task, code)
                break
            call_started = time.monotonic()
            record = {
                "attempt": attempt,
                "started_at": datetime.now(timezone.utc).isoformat(),
                "usage": None,
                "response_model": None,
                "response_id": None,
                "finish_reason": None,
                "error_code": None,
            }
            try:
                remaining = max(
                    0.001, config.max_seconds - (time.monotonic() - budget.started)
                )
                reply = provider.complete(
                    prompt,
                    timeout=min(config.request_timeout, remaining),
                    max_output_tokens=config.max_output_tokens,
                )
                record.update(
                    usage=reply.usage,
                    response_model=reply.model,
                    response_id=reply.response_id,
                    finish_reason=reply.finish_reason,
                    content=reply.content,
                )
                if reply.finish_reason != "stop":
                    decision = failed(task, "OUTPUT_NOT_COMPLETE")
                    record["error_code"] = "OUTPUT_NOT_COMPLETE"
                else:
                    parsed = json.loads(reply.content, object_pairs_hook=unique_json)
                    if not isinstance(parsed, dict) or "case_id" in parsed:
                        raise ValueError("model must not supply application identity")
                    decision = VerificationDecision.model_validate(
                        {**parsed, "case_id": task.case_id}
                    )
                    decision.check_input(task)
                # No prompt repair or semantic retry: keep the direct baseline fixed.
                break
            except ProviderError as exc:
                record["error_code"] = exc.code
                if exc.code == "HTTP_429":
                    record["retry_after_seconds"] = exc.retry_after
                    budget.rate_limited(exc.retry_after)
                decision = failed(task, exc.code)
                if exc.code in {
                    "HTTP_400",
                    "HTTP_401",
                    "HTTP_402",
                    "HTTP_403",
                    "HTTP_404",
                    "HTTP_422",
                }:
                    budget.abort(exc.code)
                if not exc.retryable or attempt == config.max_attempts:
                    break
                if exc.code != "HTTP_429":
                    time.sleep(min(2 ** (attempt - 1), 4))
            except (ValidationError, ValueError, TypeError):
                record["error_code"] = "INVALID_MODEL_DECISION"
                decision = failed(task, "INVALID_MODEL_DECISION")
                break
            finally:
                record["duration_ms"] = round(
                    (time.monotonic() - call_started) * 1000, 2
                )
                attempts.append(record)
    return {
        "case_id": task.case_id,
        "document_id": task.document_id,
        "document_sha256": task.document_sha256,
        "input_token_estimate": estimate,
        "duration_ms": round((time.monotonic() - started) * 1000, 2),
        "decision": decision.model_dump(mode="json"),
        "attempts": attempts,
    }


def snapshot_code(output: Path) -> dict:
    files = [
        *sorted((ROOT / "app/verification").glob("*.py")),
        ROOT / "requirements-verification.lock.txt",
    ]
    hashes = {}
    for path in files:
        relative = path.relative_to(ROOT)
        target = output / "code" / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        content = path.read_bytes()
        target.write_bytes(content)
        hashes[relative.as_posix()] = hashlib.sha256(content).hexdigest()
    try:
        head = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,
            timeout=10,
        ).stdout.strip()
        diff = subprocess.run(
            ["git", "diff", "--binary", "HEAD"],
            cwd=ROOT,
            capture_output=True,
            check=True,
            timeout=10,
        ).stdout
        diff_hash = hashlib.sha256(diff).hexdigest()
    except (OSError, subprocess.SubprocessError):
        head = diff_hash = None
    return {
        "git_head": head,
        "tracked_worktree_diff_sha256": diff_hash,
        "executed_sources": hashes,
    }


def run(
    inputs: Path,
    output: Path,
    *,
    provider,
    public_provider: dict,
    config: RunConfig,
    document_limit: int | None = None,
    case_limit: int | None = None,
    document_ids: tuple[str, ...] | None = None,
    task_executor=None,
    execution_profile: dict | None = None,
) -> dict:
    config.validate()
    if output.exists():
        raise ValueError("run directory exists; choose a new run ID")
    inputs_hash = digest(inputs)
    tasks = read_inputs(inputs)
    if digest(inputs) != inputs_hash:
        raise ValueError("input file changed while reading")
    if document_ids is not None:
        known = {task.document_id for task in tasks}
        if (
            not document_ids
            or len(set(document_ids)) != len(document_ids)
            or not set(document_ids) <= known
            or document_limit is not None
            or case_limit is not None
        ):
            raise ValueError(
                "choose distinct known whole documents without prefix limits"
            )
        tasks = [task for task in tasks if task.document_id in document_ids]
    if document_limit is not None:
        if document_limit < 1:
            raise ValueError("document limit must be positive")
        chosen = list(dict.fromkeys(task.document_id for task in tasks))[
            :document_limit
        ]
        tasks = [task for task in tasks if task.document_id in chosen]
    if case_limit is not None:
        if case_limit < 1:
            raise ValueError("case limit must be positive")
        tasks = tasks[:case_limit]
    if (task_executor is None) != (execution_profile is None):
        raise ValueError(
            "custom executor and execution profile must be supplied together"
        )
    profile = execution_profile or {
        "name": "full-contract-single-model",
        "prompt_version": VERSION,
        "prompt_sha256": prompt_hash(),
        "settings": {},
    }
    output.mkdir(parents=True)
    with (output / "inputs.jsonl").open("w", encoding="utf-8", newline="\n") as stream:
        for task in tasks:
            stream.write(task.model_dump_json() + "\n")
    manifest = {
        "schema_version": "contract-verification-run/v1",
        "baseline": profile["name"],
        "execution_profile": profile,
        "provider": public_provider,
        "config": asdict(config),
        "prompt_version": profile["prompt_version"],
        "prompt_sha256": profile["prompt_sha256"],
        "source_inputs_sha256": inputs_hash,
        "selected_inputs_sha256": digest(output / "inputs.jsonl"),
        "cases": len(tasks),
        "document_ids": list(dict.fromkeys(task.document_id for task in tasks)),
        "started_at": datetime.now(timezone.utc).isoformat(),
        "code": snapshot_code(output),
        "runtime_environment": {
            "python": sys.version,
            "packages": {
                name: metadata.version(name) for name in ("pydantic", "python-dotenv")
            },
        },
        "preflight": "UTF-8 serialized message bytes + 512; conservative estimate, not provider tokenizer",
        "cost": None,
        "cost_note": "No pricing snapshot supplied; not inferred from unverified rates",
        "status": "running",
    }
    manifest_path = output / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    budget = Budget(config)
    statuses = Counter()
    with (  # noqa: SIM117 - finish executor work before closing incrementally flushed artifacts
        (output / "events.jsonl").open("w", encoding="utf-8", newline="\n") as events,
        (output / "predictions.jsonl").open(
            "w", encoding="utf-8", newline="\n"
        ) as predictions,
    ):
        with ThreadPoolExecutor(max_workers=config.concurrency) as executor:
            futures = {
                executor.submit(
                    task_executor or execute_task, task, provider, config, budget
                ): task
                for task in tasks
            }
            for index, future in enumerate(as_completed(futures), 1):
                task = futures[future]
                try:
                    result = future.result()
                except Exception:  # noqa: BLE001 - emit one failed result without logging arbitrary exception text
                    result = {
                        "case_id": task.case_id,
                        "document_id": task.document_id,
                        "decision": failed(task, "RUNNER_INTERNAL_ERROR").model_dump(
                            mode="json"
                        ),
                        "duration_ms": None,
                        "attempts": [],
                    }
                events.write(json.dumps(result, ensure_ascii=False) + "\n")
                statuses[result["decision"]["status"]] += 1
                predictions.write(
                    json.dumps(result["decision"], ensure_ascii=False) + "\n"
                )
                events.flush()
                predictions.flush()
                if index % 17 == 0 or index == len(tasks):
                    print(
                        json.dumps(
                            {"completed_cases": index, "total_cases": len(tasks)}
                        ),
                        flush=True,
                    )
    manifest.update(
        status="finished",
        finished_at=datetime.now(timezone.utc).isoformat(),
        duration_seconds=round(time.monotonic() - budget.started, 2),
        calls=budget.calls,
        reserved_tokens=budget.reserved,
        predictions_sha256=digest(output / "predictions.jsonl"),
        events_sha256=digest(output / "events.jsonl"),
        status_counts=dict(statuses),
        rate_limit_events=budget.rate_limit_events,
        abort_code=budget.abort_code or None,
        outcome="complete"
        if statuses["completed"] == len(tasks)
        else ("degraded" if statuses["completed"] else "failed"),
    )
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--env-file", type=Path, default=Path(".env"))
    parser.add_argument("--model")
    parser.add_argument(
        "--site",
        type=int,
        help="Use 网站N_API_URL / 网站N_API_KEY without generic credential fallback",
    )
    parser.add_argument("--documents", type=int)
    parser.add_argument("--concurrency", type=int, default=4)
    parser.add_argument("--max-calls", type=int, default=1200)
    parser.add_argument("--max-seconds", type=float, default=3600)
    parser.add_argument("--max-reserved-tokens", type=int, default=50_000_000)
    parser.add_argument("--context-token-limit", type=int, default=131072)
    parser.add_argument("--max-output-tokens", type=int, default=1200)
    parser.add_argument("--request-timeout", type=float, default=90)
    parser.add_argument(
        "--min-request-interval",
        type=float,
        default=2,
        help="Global seconds between requests within this run",
    )
    parser.add_argument("--rate-limit-cooldown", type=float, default=30)
    parser.add_argument(
        "--max-rate-limit-events",
        type=int,
        default=2,
        help="Stop new calls after this many HTTP 429 responses in the run",
    )
    args = parser.parse_args()
    provider_config = ProviderConfig.from_env(
        args.env_file, model=args.model, site=args.site
    )
    config = RunConfig(
        concurrency=args.concurrency,
        max_calls=args.max_calls,
        max_seconds=args.max_seconds,
        max_reserved_tokens=args.max_reserved_tokens,
        context_token_limit=args.context_token_limit,
        max_output_tokens=args.max_output_tokens,
        request_timeout=args.request_timeout,
        min_request_interval=args.min_request_interval,
        rate_limit_cooldown=args.rate_limit_cooldown,
        max_rate_limit_events=args.max_rate_limit_events,
    )
    result = run(
        args.inputs,
        args.output,
        provider=ChatProvider(provider_config),
        public_provider=provider_config.public(),
        config=config,
        document_limit=args.documents,
    )
    print(
        json.dumps(
            {
                "output": str(args.output),
                "cases": result["cases"],
                "calls": result["calls"],
                "outcome": result["outcome"],
            }
        )
    )
    return 2 if result["outcome"] == "failed" else 0


if __name__ == "__main__":
    raise SystemExit(main())
