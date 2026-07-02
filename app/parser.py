"""
文档解析与条款切分

职责:
1. 从 PDF / DOCX / TXT 中抽取纯文本(full_text)
2. 将全文切分为条款 (Clause),保留字符偏移量以支持前端高亮定位

切分策略(通用商务合同):
- 优先按 "第X条" / "X. " / "X、" 等中文合同常见的条款编号切分
- 无编号时按段落(空行)兜底
- 每个条款保留 char_start/char_end,前端据此在原文上打标注

设计取舍:切分不追求语义完美,而是"稳定、可定位"。审查的语义判断交给
规则引擎和 LLM;解析层只保证结构清晰、偏移准确、绝不丢字符。
"""
from __future__ import annotations

import re
from pathlib import Path

from app.logger import get_logger
from app.models import Clause

logger = get_logger(__name__)


# --------------------------------------------------------------------------- #
# 文本抽取
# --------------------------------------------------------------------------- #
def extract_text(file_path: str | Path) -> str:
    """按扩展名分派到对应的抽取器,返回规整后的全文。"""
    path = Path(file_path)
    suffix = path.suffix.lower()

    if suffix == ".pdf":
        text = _extract_pdf(path)
    elif suffix in (".docx", ".doc"):
        text = _extract_docx(path)
    elif suffix in (".txt", ".md"):
        text = path.read_text(encoding="utf-8", errors="ignore")
    else:
        raise ValueError(f"不支持的文件类型: {suffix}")

    return _normalize(text)


def extract_text_from_bytes(data: bytes, filename: str) -> str:
    """从字节流抽取(用于 API 上传场景,避免落盘)。"""
    suffix = Path(filename).suffix.lower()

    if suffix == ".pdf":
        import io
        import pdfplumber

        parts: list[str] = []
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            for page in pdf.pages:
                parts.append(page.extract_text() or "")
        text = "\n".join(parts)
    elif suffix in (".docx", ".doc"):
        import io
        import docx

        document = docx.Document(io.BytesIO(data))
        text = "\n".join(p.text for p in document.paragraphs)
    elif suffix in (".txt", ".md"):
        text = data.decode("utf-8", errors="ignore")
    else:
        raise ValueError(f"不支持的文件类型: {suffix}")

    return _normalize(text)


def _extract_pdf(path: Path) -> str:
    import pdfplumber

    parts: list[str] = []
    with pdfplumber.open(path) as pdf:
        for page in pdf.pages:
            parts.append(page.extract_text() or "")
    return "\n".join(parts)


def _extract_docx(path: Path) -> str:
    import docx

    document = docx.Document(str(path))
    return "\n".join(p.text for p in document.paragraphs)


def _normalize(text: str) -> str:
    """规整文本:统一换行、去除多余空白,但保留段落结构。"""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    # 合并 3 个以上连续空行为 2 个(保留段落分隔)
    text = re.sub(r"\n{3,}", "\n\n", text)
    # 去除行尾空白
    text = "\n".join(line.rstrip() for line in text.split("\n"))
    return text.strip()


# --------------------------------------------------------------------------- #
# 条款切分
# --------------------------------------------------------------------------- #
# 中文合同条款编号常见形态:
#   第一条 / 第1条 / 第 十二 条
#   一、  二、
#   1. / 1、/ （1）
_CLAUSE_HEADING_PATTERNS = [
    r"第\s*[一二三四五六七八九十百零〇\d]+\s*条",   # 第X条
    r"^[一二三四五六七八九十]+[、.．]",              # 一、
    r"^\d+[、.．]\s",                                # 1. / 1、
    r"^（\s*\d+\s*）",                               # （1）
    r"^\(\s*\d+\s*\)",                               # (1)
]

# 用于识别一行是否为条款起始的组合正则(行首匹配)
_HEADING_RE = re.compile(
    "|".join(f"(?:{p})" for p in _CLAUSE_HEADING_PATTERNS),
    re.MULTILINE,
)


def split_clauses(full_text: str) -> list[Clause]:
    """
    将全文切分为条款。

    返回的每个 Clause 都带准确的 char_start/char_end(相对 full_text),
    保证 full_text[char_start:char_end] == clause.text 对应片段。
    """
    if not full_text.strip():
        return []

    # 找到所有条款起始位置(行首命中编号模式)
    boundaries = _find_clause_boundaries(full_text)

    if len(boundaries) >= 2:
        clauses = _split_by_boundaries(full_text, boundaries)
    else:
        # 没识别到合同编号结构 → 按段落兜底
        clauses = _split_by_paragraph(full_text)

    logger.info("条款切分完成: 共 %d 条", len(clauses))
    return clauses


def _find_clause_boundaries(full_text: str) -> list[int]:
    """返回所有条款起始的字符偏移(行首命中编号模式的位置)。"""
    positions: list[int] = []
    for line_match in re.finditer(r"^.*$", full_text, re.MULTILINE):
        line = line_match.group()
        stripped = line.lstrip()
        if not stripped:
            continue
        # 计算该行去掉前导空白后的起点
        lead = len(line) - len(stripped)
        start = line_match.start() + lead
        if _HEADING_RE.match(stripped):
            positions.append(start)
    return positions


def _split_by_boundaries(full_text: str, boundaries: list[int]) -> list[Clause]:
    """按识别到的条款边界切分。"""
    clauses: list[Clause] = []
    # 若第一个边界之前还有文本(如合同抬头、甲乙方信息),作为前言条款
    if boundaries[0] > 0:
        preamble = full_text[: boundaries[0]].strip()
        if preamble:
            clauses.append(
                _make_clause(len(clauses), preamble, full_text, 0, boundaries[0])
            )

    for i, start in enumerate(boundaries):
        end = boundaries[i + 1] if i + 1 < len(boundaries) else len(full_text)
        segment = full_text[start:end].strip()
        if segment:
            clauses.append(_make_clause(len(clauses), segment, full_text, start, end))

    return clauses


def _split_by_paragraph(full_text: str) -> list[Clause]:
    """兜底:按空行分段。"""
    clauses: list[Clause] = []
    cursor = 0
    for para in re.split(r"\n\s*\n", full_text):
        stripped = para.strip()
        if not stripped:
            cursor += len(para) + 2
            continue
        start = full_text.find(stripped, cursor)
        if start < 0:
            start = cursor
        end = start + len(stripped)
        clauses.append(_make_clause(len(clauses), stripped, full_text, start, end))
        cursor = end
    return clauses


def _make_clause(
    index: int, text: str, full_text: str, raw_start: int, raw_end: int
) -> Clause:
    """构造 Clause,修正偏移量使其精确对应 strip 后的 text。"""
    # raw 区间可能含前后空白;重新定位 text 在 full_text 中的精确位置
    start = full_text.find(text[:30], raw_start) if len(text) >= 30 else raw_start
    if start < 0:
        start = raw_start
    end = start + len(text)

    heading = _extract_heading(text)
    return Clause(
        id=f"c-{index + 1:03d}",
        index=index,
        heading=heading,
        text=text,
        char_start=start,
        char_end=end,
    )


def _extract_heading(text: str) -> str | None:
    """从条款正文首行提取标题(如 '第五条 付款方式')。"""
    first_line = text.split("\n", 1)[0].strip()
    # 标题一般较短
    if len(first_line) <= 40:
        return first_line
    # 长首行:只取编号部分作为标题
    m = _HEADING_RE.match(first_line)
    if m:
        return first_line[: m.end() + 12].strip()
    return None
