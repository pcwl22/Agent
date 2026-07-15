"""Evaluation data and summary helpers."""
from __future__ import annotations

import json
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, TypeVar

from app.contract_taxonomy import infer_contract_type
from app.dependencies import get_agent
from app.models import ReviewPerspective
from app.schemas import EvaluationCaseResult, EvaluationSummary
from app.services import dlp

_DATA_LOCK = threading.RLock()
_T = TypeVar("_T")


class EvaluationRecordNotFound(LookupError):
    """Raised when an atomic evaluation-data update cannot find its target."""


class EvaluationStateConflict(RuntimeError):
    """Raised when a compare-and-set update observes an unexpected state."""


def build_evaluation_summary(
    agent: Any | None = None,
    *,
    samples: list[dict[str, Any]] | None = None,
    trend: list[dict[str, Any]] | None = None,
) -> EvaluationSummary:
    return build_summary_from_cases(
        load_real_samples() if samples is None else samples,
        trend=load_evaluation_trend(limit=12) if trend is None else trend,
        agent=agent,
    )


def build_summary_from_cases(
    cases: list[dict],
    *,
    samples_dir: Path | None = None,
    trend: list[dict[str, Any]] | None = None,
    agent: Any | None = None,
) -> EvaluationSummary:
    results: list[EvaluationCaseResult] = []
    rule_agent = agent or get_agent()
    for case in cases:
        if "text" in case or "redacted_text" in case:
            full_text = case.get("text") or case.get("redacted_text") or ""
        else:
            if samples_dir is None:
                raise ValueError("samples_dir is required for file-based evaluation cases")
            path = samples_dir / case["file"]
            full_text = path.read_text(encoding="utf-8")
        case_name = case.get("file") or case.get("sample_id") or case.get("name") or "sample"
        contract_type, _ = infer_contract_type(case_name, full_text)
        perspective = ReviewPerspective(
            case.get("review_perspective", ReviewPerspective.NEUTRAL.value)
        )
        findings = rule_agent.rule_engine.test_text(
            full_text,
            contract_type=contract_type,
            review_perspective=perspective,
        )
        hit = {finding.evidence.rule_id for finding in findings if finding.evidence.rule_id}
        expected = set(case.get("expected_rule_ids", []))
        must_not = set(case.get("must_not_hit", []))
        matched = expected & hit
        missed = expected - hit
        violations = must_not & hit
        unexpected = hit - expected - must_not
        recall = len(matched) / len(expected) if expected else 1.0
        results.append(
            EvaluationCaseResult(
                file=case_name,
                recall=recall,
                passed=not missed and not violations and not unexpected,
                matched=sorted(matched),
                missed=sorted(missed),
                violations=sorted(violations),
                unexpected=sorted(unexpected),
            )
        )

    case_count = len(results)
    passed = sum(1 for result in results if result.passed)
    return EvaluationSummary(
        cases=case_count,
        passed=passed,
        failed=case_count - passed,
        average_recall=(
            sum(result.recall for result in results) / case_count if case_count else 0.0
        ),
        missed=sum(len(result.missed) for result in results),
        violations=sum(len(result.violations) for result in results),
        unexpected=sum(len(result.unexpected) for result in results),
        results=results,
        trend=trend or [],
    )


def synthetic_eval_cases() -> list[dict]:
    """Generate deterministic synthetic samples for broader rule regression."""
    base_safe = (
        "甲方与乙方签订本合同。服务内容为软件开发与维护。合同价款为人民币100000元。"
        "乙方应在30日内完成交付。任一方违约应承担直接损失。争议提交北京仲裁委员会。"
        "双方应对商业秘密承担保密义务。不可抗力导致迟延的,双方互不承担责任。"
        "合同期限为一年。"
    )
    base_safe += (
        "乙方应维持与服务风险相匹配的商业责任保险,并按甲方要求提交有效保单或保险凭证。"
        "甲方有权在合理提前通知后检查与本合同履行相关的记录和账簿,乙方应配合审计。"
    )
    scenarios = [
        ("long_payment", "甲方应在收到发票后90日内付款。", ["R-PATTERN-PAYMENT-CYCLE"]),
        ("penalty", "任何逾期付款应按每日50%支付违约金。", ["R-PATTERN-PENALTY-RATE-DAILY"]),
        ("unlimited", "乙方应对甲方全部损失承担无限连带责任。", ["R-PATTERN-UNLIMITED-LIABILITY"]),
        ("ip_assignment", "乙方在履约中形成的全部知识产权归甲方所有。", ["R-PATTERN-IP-ASSIGNMENT"]),
        ("exclusive", "乙方不得向任何第三方提供类似服务,双方合作具有排他性。", ["R-PATTERN-EXCLUSIVE"]),
        ("no_termination", "合同期限内乙方不得单方解除本合同。", ["R-PATTERN-NO-TERMINATION"]),
        ("auto_renew", "期限届满前未书面通知的,本合同自动续期一年。", ["R-PATTERN-AUTO-RENEW"]),
        ("unilateral_change", "甲方有权单方调整服务范围和费用标准。", ["R-PATTERN-UNILATERAL-CHANGE"]),
        ("vague_time", "乙方应尽快完成上线。", ["R-PATTERN-VAGUE-TIME"]),
    ]
    cases: list[dict] = []
    for idx in range(45):
        name, clause, expected = scenarios[idx % len(scenarios)]
        extra = scenarios[(idx * 3 + 1) % len(scenarios)]
        use_two = idx % 4 == 0
        expected_ids = expected + (extra[2] if use_two else [])
        text = base_safe + clause + (extra[1] if use_two else "")
        cases.append(
            {
                "file": f"synthetic_{idx + 1:02d}_{name}.txt",
                "text": text,
                "expected_rule_ids": sorted(set(expected_ids)),
                "must_not_hit": [],
            }
        )
    return cases


def evaluation_runs_path() -> Path:
    return Path(__file__).resolve().parent.parent / "data" / "evaluation_runs.json"


def real_samples_path() -> Path:
    return Path(__file__).resolve().parent.parent / "data" / "real_eval_samples.json"


def rule_candidates_path() -> Path:
    return Path(__file__).resolve().parent.parent / "data" / "rule_candidates.json"


def load_real_samples() -> list[dict[str, Any]]:
    with _DATA_LOCK:
        return _load_json_list(real_samples_path())


def load_rule_candidates() -> list[dict[str, Any]]:
    with _DATA_LOCK:
        return _load_json_list(rule_candidates_path())


def redact_text(text: str) -> str:
    """Backward-compatible entry point for the unified DLP service."""
    return dlp.redact_text(text)


def load_evaluation_trend(limit: int = 12) -> list[dict[str, Any]]:
    with _DATA_LOCK:
        runs = _load_json_list(evaluation_runs_path())
        return list(reversed(runs[-limit:]))


def record_evaluation_run(summary: EvaluationSummary) -> None:
    def record(runs: list[dict[str, Any]]) -> None:
        runs.append(
            {
                "created_at": datetime.now(timezone.utc).isoformat(),
                "cases": summary.cases,
                "passed": summary.passed,
                "failed": summary.failed,
                "average_recall": summary.average_recall,
                "missed": summary.missed,
                "violations": summary.violations,
                "unexpected": summary.unexpected,
            }
        )
        del runs[:-100]

    mutate_evaluation_runs(record)


def reset_evaluation_runs() -> None:
    """Clear recorded evaluation trend history while keeping samples and rules intact."""
    mutate_evaluation_runs(lambda runs: runs.clear())


def mutate_real_samples(mutator: Callable[[list[dict[str, Any]]], _T]) -> _T:
    """Atomically load, mutate, and persist the real-sample collection."""
    return _mutate_json_list(real_samples_path(), mutator)


def mutate_rule_candidates(mutator: Callable[[list[dict[str, Any]]], _T]) -> _T:
    """Atomically load, mutate, and persist the rule-candidate collection."""
    return _mutate_json_list(rule_candidates_path(), mutator)


def mutate_evaluation_runs(mutator: Callable[[list[dict[str, Any]]], _T]) -> _T:
    """Atomically load, mutate, and persist the evaluation-run collection."""
    return _mutate_json_list(evaluation_runs_path(), mutator)


def transition_rule_candidate(
    candidate_id: str,
    *,
    expected_status: str,
    new_status: str,
) -> dict[str, Any]:
    """Compare-and-set a candidate status and return the persisted candidate."""

    def transition(candidates: list[dict[str, Any]]) -> dict[str, Any]:
        for candidate in candidates:
            if str(candidate.get("candidate_id")) != candidate_id:
                continue
            current_status = str(candidate.get("status", "open"))
            if current_status != expected_status:
                raise EvaluationStateConflict(
                    f"candidate {candidate_id} is {current_status}, expected {expected_status}"
                )
            candidate["status"] = new_status
            return dict(candidate)
        raise EvaluationRecordNotFound(candidate_id)

    return mutate_rule_candidates(transition)


def save_real_samples(samples: list[dict]) -> None:
    with _DATA_LOCK:
        _write_json(real_samples_path(), samples)


def save_rule_candidates(candidates: list[dict]) -> None:
    with _DATA_LOCK:
        _write_json(rule_candidates_path(), candidates)


def _load_json_list(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return []
    return data if isinstance(data, list) else []


def _mutate_json_list(path: Path, mutator: Callable[[list[dict[str, Any]]], _T]) -> _T:
    with _DATA_LOCK:
        records = _load_json_list(path)
        result = mutator(records)
        _write_json(path, records)
        return result


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", dir=path.parent, delete=False, suffix=".tmp"
    ) as tmp:
        json.dump(payload, tmp, ensure_ascii=False, indent=2)
        tmp_path = Path(tmp.name)
    tmp_path.replace(path)
