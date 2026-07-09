"""Evaluation data and summary helpers."""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.contract_taxonomy import infer_contract_type
from app.dependencies import get_agent
from app.schemas import EvaluationCaseResult, EvaluationSummary


def build_evaluation_summary(agent: Any | None = None) -> EvaluationSummary:
    root = Path(__file__).resolve().parent.parent
    eval_path = root / "eval" / "eval_set.json"
    samples_dir = root / "samples"
    cases = json.loads(eval_path.read_text(encoding="utf-8")).get("cases", [])
    cases = cases + synthetic_eval_cases()
    return build_summary_from_cases(
        cases,
        samples_dir=samples_dir,
        include_cuad=True,
        trend=load_evaluation_trend(limit=12),
        agent=agent,
    )


def build_summary_from_cases(
    cases: list[dict],
    *,
    samples_dir: Path | None = None,
    include_cuad: bool = True,
    trend: list[dict[str, Any]] | None = None,
    agent: Any | None = None,
) -> EvaluationSummary:
    root = Path(__file__).resolve().parent.parent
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
        findings = rule_agent.rule_engine.test_text(full_text, contract_type=contract_type)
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
                passed=not missed and not violations,
                matched=sorted(matched),
                missed=sorted(missed),
                violations=sorted(violations),
                unexpected=sorted(unexpected),
            )
        )

    cuad_path = root / "data" / "external" / "cuad" / "CUADv1.json"
    cuad_stats = {"documents": 0, "qas": 0, "answers": 0}
    if include_cuad and cuad_path.exists():
        from app.cuad import dataset_stats, load_cuad

        cuad_stats = dataset_stats(load_cuad(cuad_path))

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
        cuad_available=include_cuad and cuad_path.exists(),
        cuad_documents=int(cuad_stats.get("documents", 0)),
        cuad_qas=int(cuad_stats.get("qas", 0)),
        cuad_answers=int(cuad_stats.get("answers", 0)),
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
        ("penalty", "任何逾期付款应按每日50%支付违约金。", ["R-PATTERN-PENALTY-RATE"]),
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
    path = real_samples_path()
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return []
    return data if isinstance(data, list) else []


def load_rule_candidates() -> list[dict[str, Any]]:
    path = rule_candidates_path()
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return []
    return data if isinstance(data, list) else []


def redact_text(text: str) -> str:
    """Mask common sensitive fields before storing real-contract samples."""
    redacted = text
    redacted = re.sub(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", "[邮箱]", redacted)
    redacted = re.sub(r"1[3-9]\d{9}", "[手机号]", redacted)
    redacted = re.sub(r"\b\d{15}(\d{2}[0-9Xx])?\b", "[证件号]", redacted)
    redacted = re.sub(r"(人民币|¥|￥)\s?\d+(?:\.\d+)?", r"\1[金额]", redacted)
    redacted = re.sub(r"\d+(?:\.\d+)?\s?(万元|元|人民币)", r"[金额]\1", redacted)
    return redacted


def load_evaluation_trend(limit: int = 12) -> list[dict[str, Any]]:
    path = evaluation_runs_path()
    if not path.exists():
        return []
    try:
        runs = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return []
    return list(reversed(runs[-limit:]))


def record_evaluation_run(summary: EvaluationSummary) -> None:
    path = evaluation_runs_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    runs = list(reversed(summary.trend))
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
    path.write_text(
        json.dumps(runs[-100:], ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
