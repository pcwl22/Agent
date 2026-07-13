"""Deterministic DLP helpers for feedback-derived persistent data.

The contract-review runtime may inspect raw text, while feedback iteration must
persist only category placeholders and non-content provenance references.  The
rules below intentionally prefer explainable, high-precision matches over
guessing at every possible entity.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Any, Iterable, Sequence


@dataclass(frozen=True, slots=True)
class SensitiveFinding:
    kind: str
    start: int
    end: int
    placeholder: str
    reason: str


@dataclass(frozen=True, slots=True)
class ProtectedExamples:
    examples: list[str]
    fingerprints: list[str]
    source_refs: list[str]


@dataclass(frozen=True, slots=True)
class _Candidate:
    kind: str
    start: int
    end: int
    placeholder: str
    reason: str
    priority: int


_EMAIL_RE = re.compile(r"(?<![\w.+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}(?![\w.-])")
_MOBILE_RE = re.compile(r"(?<!\d)(?:(?:\+?86)[ -]?)?1[3-9]\d{9}(?!\d)")
_CHINA_ID_RE = re.compile(r"(?<![0-9A-Za-z])(?:\d{17}[0-9Xx]|\d{15})(?![0-9A-Za-z])")
_BANK_CARD_RE = re.compile(r"(?<!\d)(?:\d[ -]?){15,18}\d(?!\d)")
_USCC_RE = re.compile(r"(?<![0-9A-Z])[0-9ABCDEFGHJKLMNPQRTUWXY]{18}(?![0-9A-Z])", re.IGNORECASE)
_LABELED_USCC_RE = re.compile(
    r"(?P<prefix>(?:统一社会信用代码|社会信用代码|信用代码)\s*[:：]\s*)"
    r"(?P<value>[0-9A-Z]{18})(?=$|[，,。；;、\s])",
    re.IGNORECASE,
)
_ACCOUNT_RE = re.compile(
    r"(?P<prefix>(?:(?:收款|付款|结算|银行|对公)\s*)?(?:账号|帐号|账户)\s*[:：]\s*)"
    r"(?P<value>[A-Za-z0-9][A-Za-z0-9 _-]{5,39})(?=$|[，,。；;、\n])"
)
_AMOUNT_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:人民币|RMB|CNY|[¥￥])\s*"
    r"(?:\d[\d,]*(?:\.\d+)?|[零〇一二三四五六七八九十百千万亿壹贰叁肆伍陆柒捌玖拾佰仟萬億]+)"
    r"\s*(?:亿元|万元|元)?"
    r"|(?<![\d.])\d[\d,]*(?:\.\d+)?\s*(?:亿元|万元|元)(?![\u4e00-\u9fff])",
    re.IGNORECASE,
)
_NAME_RE = re.compile(
    r"(?P<prefix>(?:联系人姓名|联系人|姓名|法定代表人|负责人|经办人|授权代表)\s*[:：]\s*)"
    r"(?P<value>[\u4e00-\u9fff][\u4e00-\u9fff·]{1,5})(?=$|[，,。；;、\s])"
)
_COMPANY_RE = re.compile(
    r"(?P<prefix>(?:(?:公司|企业|单位|甲方|乙方|供应商|客户)(?:全称|名称)?|主体名称)\s*[:：]\s*)"
    r"(?P<value>[\u4e00-\u9fffA-Za-z0-9（）()·\-]{2,50}?"
    r"(?:股份有限公司|有限责任公司|有限公司|合伙企业|事务所|研究院|集团|公司|中心|厂))"
    r"(?=$|[，,。；;、\s])"
)
_ADDRESS_RE = re.compile(
    r"(?P<prefix>(?:注册地址|联系地址|通讯地址|送达地址|经营地址|住所|地址)\s*[:：]\s*)"
    r"(?P<value>[^，,。；;\n]{5,100})(?=$|[，,。；;\n])"
)
_ADDRESS_MARKER_RE = re.compile(
    r"(?:省|自治区|特别行政区|市|区|县|旗|镇|乡|街道|路|街|巷|弄|号|栋|楼|室)"
)

_USCC_CHARS = "0123456789ABCDEFGHJKLMNPQRTUWXY"
_USCC_WEIGHTS = (1, 3, 9, 27, 19, 26, 16, 17, 20, 29, 25, 13, 8, 24, 10, 30, 28)

_TOKEN_PATTERNS = {
    "[姓名]": r"(?:[\u4e00-\u9fff][\u4e00-\u9fff·]{1,5}|\[姓名\])",
    "[身份证号]": r"(?:\d{17}[0-9Xx]|\d{15}|\[身份证号\])",
    "[银行卡]": r"(?:(?:\d[ -]?){15,18}\d|\[银行卡\])",
    "[统一社会信用代码]": r"(?:[0-9A-HJ-NP-RT-UW-Y]{18}|\[统一社会信用代码\])",
    "[手机号]": r"(?:(?:(?:\+?86)[ -]?)?1[3-9]\d{9}|\[手机号\])",
    "[邮箱]": r"(?:[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}|\[邮箱\])",
    "[金额]": (
        r"(?:(?:人民币|RMB|CNY|[¥￥])?\s*\d[\d,]*(?:\.\d+)?\s*(?:亿元|万元|元)?"
        r"|\[金额\])"
    ),
    "[账号]": r"(?:[A-Za-z0-9][A-Za-z0-9 _-]{5,39}|\[账号\])",
    "[企业名称]": (
        r"(?:[\u4e00-\u9fffA-Za-z0-9（）()·\-]{2,50}?"
        r"(?:股份有限公司|有限责任公司|有限公司|合伙企业|事务所|研究院|集团|公司|中心|厂)"
        r"|\[企业名称\])"
    ),
    "[地址]": r"(?:[^，,。；;\n]{5,100}|\[地址\])",
}
_TOKEN_RE = re.compile("(" + "|".join(re.escape(token) for token in _TOKEN_PATTERNS) + ")")


def detect_sensitive_data(text: str) -> list[SensitiveFinding]:
    """Return non-overlapping, explainable sensitive spans in source order."""
    if not text:
        return []
    candidates: list[_Candidate] = []
    _collect(candidates, _EMAIL_RE.finditer(text), "email", "[邮箱]", "电子邮箱格式", 80)
    _collect(candidates, _MOBILE_RE.finditer(text), "mobile_phone", "[手机号]", "中国大陆手机号格式", 82)
    _collect_validated(
        candidates,
        _CHINA_ID_RE.finditer(text),
        _valid_china_id,
        "china_id",
        "[身份证号]",
        "中国居民身份证格式与校验位",
        88,
    )
    _collect_validated(
        candidates,
        _BANK_CARD_RE.finditer(text),
        lambda value: _luhn_valid(re.sub(r"\D", "", value)),
        "bank_card",
        "[银行卡]",
        "16-19 位银行卡号与 Luhn 校验",
        86,
    )
    _collect_validated(
        candidates,
        _USCC_RE.finditer(text),
        _valid_uscc,
        "unified_social_credit_code",
        "[统一社会信用代码]",
        "统一社会信用代码字符集与校验位",
        90,
    )
    _collect_group(
        candidates,
        _LABELED_USCC_RE.finditer(text),
        "unified_social_credit_code",
        "[统一社会信用代码]",
        "明确统一社会信用代码字段",
        91,
    )
    _collect_group(candidates, _ACCOUNT_RE.finditer(text), "account", "[账号]", "明确账号/账户字段", 84)
    _collect(candidates, _AMOUNT_RE.finditer(text), "amount", "[金额]", "明确币种或金额单位", 75)
    _collect_group(candidates, _NAME_RE.finditer(text), "person_name", "[姓名]", "明确姓名/联系人字段", 94)
    _collect_group(candidates, _COMPANY_RE.finditer(text), "company_name", "[企业名称]", "明确主体名称字段", 95)
    for match in _ADDRESS_RE.finditer(text):
        value = match.group("value")
        if _ADDRESS_MARKER_RE.search(value):
            candidates.append(
                _Candidate(
                    "address",
                    match.start("value"),
                    match.end("value"),
                    "[地址]",
                    "明确地址字段且包含行政区划或道路门牌",
                    96,
                )
            )
    selected: list[_Candidate] = []
    for candidate in sorted(candidates, key=lambda item: (item.start, -item.priority, -(item.end - item.start))):
        if any(candidate.start < item.end and item.start < candidate.end for item in selected):
            continue
        selected.append(candidate)
    selected.sort(key=lambda item: item.start)
    return [
        SensitiveFinding(item.kind, item.start, item.end, item.placeholder, item.reason)
        for item in selected
    ]


def redact_text(text: str) -> str:
    """Replace detected values while retaining surrounding legal context."""
    if not text:
        return text
    findings = detect_sensitive_data(text)
    if not findings:
        return text
    chunks: list[str] = []
    cursor = 0
    for finding in findings:
        chunks.append(text[cursor:finding.start])
        chunks.append(finding.placeholder)
        cursor = finding.end
    chunks.append(text[cursor:])
    return "".join(chunks)


def redact_data(value: Any) -> Any:
    """Recursively redact string values before audit/log persistence."""
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, dict):
        return {str(key): redact_data(item) for key, item in value.items()}
    if isinstance(value, list):
        return [redact_data(item) for item in value]
    if isinstance(value, tuple):
        return tuple(redact_data(item) for item in value)
    if isinstance(value, set):
        return {redact_data(item) for item in value}
    return value


def fingerprint_text(text: str) -> str:
    """Fingerprint normalized redacted content, never the raw identifier."""
    normalized = " ".join(redact_text(text).split())
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def protect_examples(
    examples: Iterable[str],
    *,
    source_refs: Sequence[str] | None = None,
    limit: int = 5,
) -> ProtectedExamples:
    """Redact/deduplicate examples and retain only content-free provenance."""
    protected: list[str] = []
    fingerprints: list[str] = []
    seen: set[str] = set()
    for example in examples:
        if not isinstance(example, str) or not example.strip():
            continue
        redacted = redact_text(example).strip()
        normalized = " ".join(redacted.split())
        if not normalized or normalized in seen:
            continue
        seen.add(normalized)
        protected.append(redacted)
        fingerprints.append(hashlib.sha256(normalized.encode("utf-8")).hexdigest())
        if len(protected) >= max(1, limit):
            break
    safe_refs: list[str] = []
    seen_refs: set[str] = set()
    for source_ref in source_refs or ():
        safe = redact_text(str(source_ref)).strip()
        if safe and safe not in seen_refs:
            seen_refs.add(safe)
            safe_refs.append(safe)
    return ProtectedExamples(protected, fingerprints, safe_refs)


def redacted_text_to_regex(text: str, *, max_length: int = 180) -> str:
    """Compile redacted evidence into a regex matching raw or redacted input."""
    normalized = " ".join(redact_text(text).split())[:max_length]
    if not normalized:
        return ""
    output: list[str] = []
    cursor = 0
    for match in _TOKEN_RE.finditer(normalized):
        output.append(re.escape(normalized[cursor:match.start()]))
        output.append(_TOKEN_PATTERNS[match.group(0)])
        cursor = match.end()
    output.append(re.escape(normalized[cursor:]))
    return "".join(output)


def _collect(
    output: list[_Candidate],
    matches: Iterable[re.Match[str]],
    kind: str,
    placeholder: str,
    reason: str,
    priority: int,
) -> None:
    for match in matches:
        output.append(_Candidate(kind, match.start(), match.end(), placeholder, reason, priority))


def _collect_group(
    output: list[_Candidate],
    matches: Iterable[re.Match[str]],
    kind: str,
    placeholder: str,
    reason: str,
    priority: int,
) -> None:
    for match in matches:
        output.append(
            _Candidate(kind, match.start("value"), match.end("value"), placeholder, reason, priority)
        )


def _collect_validated(
    output: list[_Candidate],
    matches: Iterable[re.Match[str]],
    validator: Any,
    kind: str,
    placeholder: str,
    reason: str,
    priority: int,
) -> None:
    for match in matches:
        if validator(match.group(0)):
            output.append(_Candidate(kind, match.start(), match.end(), placeholder, reason, priority))


def _valid_china_id(value: str) -> bool:
    value = value.upper()
    if len(value) == 15:
        return value.isdigit() and _valid_birth_date("19" + value[6:12])
    if len(value) != 18 or not value[:17].isdigit() or value[-1] not in "0123456789X":
        return False
    if not _valid_birth_date(value[6:14]):
        return False
    weights = (7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2)
    checks = "10X98765432"
    return checks[sum(int(number) * weight for number, weight in zip(value[:17], weights)) % 11] == value[-1]


def _valid_birth_date(value: str) -> bool:
    try:
        from datetime import datetime

        datetime.strptime(value, "%Y%m%d")
    except ValueError:
        return False
    return True


def _luhn_valid(value: str) -> bool:
    if not value.isdigit() or not 16 <= len(value) <= 19:
        return False
    total = 0
    parity = len(value) % 2
    for index, character in enumerate(value):
        digit = int(character)
        if index % 2 == parity:
            digit *= 2
            if digit > 9:
                digit -= 9
        total += digit
    return total % 10 == 0


def _valid_uscc(value: str) -> bool:
    value = value.upper()
    if len(value) != 18 or any(character not in _USCC_CHARS for character in value):
        return False
    total = sum(_USCC_CHARS.index(character) * weight for character, weight in zip(value[:17], _USCC_WEIGHTS))
    expected = _USCC_CHARS[(31 - total % 31) % 31]
    return value[-1] == expected
