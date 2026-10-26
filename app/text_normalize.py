"""
匹配用文本规范化 + 中文数值解析

为什么需要:
    规则正则大多只认半角阿拉伯数字与半角 `%`,但真实合同里违约金/费率/期限
    大量写成「万分之五」「百分之八」「２０％」(全角)「九十日」——导致最大来源的漏检。

设计:
    1. normalize_for_match: **长度守恒**的全角→半角规范化。
       每个字符一对一映射,因此在规范化文本上得到的匹配区间 [s, e)
       可以原样切回**原文** original[s:e] 得到忠实的引用片段,偏移不漂移。
       (刻意不在此做"中文数字→阿拉伯数字"这种改变长度的替换,以免偏移失真;
        中文数字交给下面的解析函数处理。)
    2. parse_cn_number: 中文数字串 → float(十五=15, 九十=90, 零点五=0.5)。
    3. parse_rate_percent: 从片段里解析出**百分比数值**(单位:%),
       统一 万分之X / 千分之X / 百分之X / X成 / X% 各种形态。
    4. parse_number: 从片段里解析出第一个数值(阿拉伯或中文),用于期限类阈值。
"""
from __future__ import annotations

import re
from typing import Optional

# --------------------------------------------------------------------------- #
# 1) 长度守恒的全角→半角规范化
# --------------------------------------------------------------------------- #
# 一对一码点映射表:全角 ！-～ (FF01-FF5E) → 半角 !-~,全角空格 → 半角空格。
_FULLWIDTH_TABLE = {o: o - 0xFEE0 for o in range(0xFF01, 0xFF5F)}
_FULLWIDTH_TABLE[0x3000] = 0x20


def normalize_for_match(text: str) -> str:
    """全角字母/数字/标点 → 半角;全角空格 → 半角空格。长度逐字符守恒。

    因为一对一映射,规范化文本上的匹配区间可直接切回原文定位。
    """
    return text.translate(_FULLWIDTH_TABLE)


# --------------------------------------------------------------------------- #
# 2) 中文数字 → 数值
# --------------------------------------------------------------------------- #
_CN_DIGITS = {
    "零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
    "五": 5, "六": 6, "七": 7, "八": 8, "九": 9,
}
_CN_UNITS = {"十": 10, "百": 100, "千": 1000}
_CN_BIG = {"万": 10000, "亿": 100000000}
_CN_CHARS = set(_CN_DIGITS) | set(_CN_UNITS) | set(_CN_BIG) | {"点"}


def parse_cn_number(s: str) -> Optional[float]:
    """中文数值解析。支持单位式、逐位数字(一二〇)与 X点Y 小数。"""
    s = s.strip()
    if not s:
        return None

    # Digit-by-digit spellings (一二〇、二〇二六) have no multiplier units.
    # The unit algorithm below would otherwise keep only their final digit.
    if all(ch in _CN_DIGITS for ch in s):
        return float("".join(str(_CN_DIGITS[ch]) for ch in s))

    if "点" in s:  # 小数:整数部分.小数部分(逐位)
        left, right = s.split("点", 1)
        base = parse_cn_number(left) if left.strip() else 0.0
        if base is None:
            return None
        # Accumulate digits as integers; repeated floating-point additions can
        # turn 零点零五 into 0.05000000000000001 and falsely exceed a 0.05 gate.
        frac, scale = 0, 1
        for ch in right:
            if ch in _CN_DIGITS:
                frac = frac * 10 + _CN_DIGITS[ch]
                scale *= 10
            else:
                break
        return base + frac / scale

    total = 0          # 已结算的"万/亿"大节
    section = 0        # 当前万以内的累加
    number = 0         # 当前待乘单位的数字
    seen = False
    for ch in s:
        if ch in _CN_DIGITS:
            number = _CN_DIGITS[ch]
            seen = True
        elif ch in _CN_UNITS:
            unit = _CN_UNITS[ch]
            section += (number or 1) * unit  # 「十五」的十 => 10
            number = 0
            seen = True
        elif ch in _CN_BIG:
            big = _CN_BIG[ch]
            section = (section + number) * big
            total += section
            section = 0
            number = 0
            seen = True
        else:
            break
    if not seen:
        return None
    return float(total + section + number)


def _parse_any_number(token: str) -> Optional[float]:
    """token 可能是阿拉伯数字(含小数)或中文数字。"""
    token = token.strip()
    if re.fullmatch(r"\d+(?:\.\d+)?", token):
        return float(token)
    return parse_cn_number(token)


# --------------------------------------------------------------------------- #
# 3) 费率百分比解析(统一到 % 数值)
# --------------------------------------------------------------------------- #
_NUM_TOKEN = r"[0-9零〇一二两三四五六七八九十百千点.]+"
_FEN_RE = re.compile(rf"(万分之|千分之|百分之)\s*({_NUM_TOKEN})")
_CHENG_RE = re.compile(rf"({_NUM_TOKEN})\s*成(?!本)")  # 三成=30%,排除"成本"
_PCT_RE = re.compile(r"(\d+(?:\.\d+)?)\s*%")


def parse_rate_percent(text: str) -> Optional[float]:
    """从片段解析费率,返回**百分比数值**(如 万分之五 → 0.05,百分之八 → 8)。

    需先经 normalize_for_match(全角％ 已转半角 %)。取第一个可解析形态。
    """
    candidates: list[tuple[int, float]] = []

    m = _FEN_RE.search(text)
    if m:
        val = _parse_any_number(m.group(2))
        if val is not None:
            factor = {"万分之": 0.01, "千分之": 0.1, "百分之": 1.0}[m.group(1)]
            candidates.append((m.start(), val * factor))

    m = _PCT_RE.search(text)
    if m:
        candidates.append((m.start(), float(m.group(1))))

    m = _CHENG_RE.search(text)
    if m:
        val = _parse_any_number(m.group(1))
        if val is not None:
            candidates.append((m.start(), val * 10.0))

    if not candidates:
        return None
    candidates.sort(key=lambda c: c[0])  # 取文本中最靠前的费率形态
    return candidates[0][1]


_DAILY_MARKER_RE = re.compile(r"(?:每|按|逐)?\s*[日天]")


def parse_daily_rate(text: str) -> Optional[float]:
    """解析**日费率**:取紧跟"每/按/逐 日/天"标记之后的费率。

    为什么单独一个函数:一条违约金条款常同时含总额比例与日费率
    (如「应补偿金额的20%,并按每日万分之五」),parse_rate_percent 只会取最靠前的
    (20%),把日费率误判。这里锚定到日标记之后,取该标记后的第一个费率。
    """
    for m in _DAILY_MARKER_RE.finditer(text):
        rate = parse_rate_percent(text[m.end():])
        if rate is not None:
            return rate
    return parse_rate_percent(text)


# --------------------------------------------------------------------------- #
# 4) 通用数值解析(期限/天数类阈值)
# --------------------------------------------------------------------------- #
_ARABIC_RE = re.compile(r"\d+(?:\.\d+)?")
_CN_RUN_RE = re.compile(rf"[{''.join(_CN_DIGITS)}{''.join(_CN_UNITS)}{''.join(_CN_BIG)}点]+")


def parse_number(text: str) -> Optional[float]:
    """取片段中第一个数值,阿拉伯优先,其次中文数字。用于天数/期限阈值。"""
    a = _ARABIC_RE.search(text)
    c = _CN_RUN_RE.search(text)
    cands: list[tuple[int, Optional[float]]] = []
    if a:
        cands.append((a.start(), float(a.group())))
    if c:
        cands.append((c.start(), parse_cn_number(c.group())))
    cands = [(pos, v) for pos, v in cands if v is not None]
    if not cands:
        return None
    cands.sort(key=lambda x: x[0])
    return cands[0][1]


# 负向后顾排除日期形态:「6月30日」的 30 是日号不是天数(前邻是「月」);
# 同时排除数字/小数点前邻,防止从数值中段开始(如「90.5日」回退成「5日」)。
_DAYS_RE = re.compile(
    r"(?<![月0-9零〇一二两三四五六七八九十百千点.])"
    r"([0-9]+(?:\.[0-9]+)?|[零〇一二两三四五六七八九十百千]+(?:点[零〇一二两三四五六七八九]+)?)"
    r"\s*(?:(?:个)?(?:工作|自然)日|天|日)"
)


def parse_duration_days(text: str) -> Optional[float]:
    """取直接挂在天/日、工作日、自然日上的整数或小数,忽略日期。

    返回条款写明的天数,不把工作日换算为自然日。

    为什么不用 parse_number:付款条款常含日期(如「2027年6月30日」),
    parse_number 会取到最靠前的 2027(年份)误判为 2027 天;这里锚定到日单位,
    并排除「X月N日」的日期形态,只认真正的期限天数。取不到时返回 None,
    由调用方走「降级 + 人工确认」路径,而不是拿日号当天数误判阈值。
    """
    for m in _DAYS_RE.finditer(text):
        # OCR/formatting can insert whitespace in a date, e.g. 10月 2日.
        if re.search(r"月\s*$", text[:m.start()]):
            continue
        return _parse_any_number(m.group(1))
    return None
