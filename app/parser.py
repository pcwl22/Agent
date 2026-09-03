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

import io
import subprocess
import re
import sys
import zipfile
from pathlib import Path

from app.config import settings
from app.logger import get_logger
from app.models import Clause

logger = get_logger(__name__)


class ContractParseError(ValueError):
    """Uploaded content cannot be parsed as its declared contract format."""


class ContractLimitError(ContractParseError):
    """Uploaded content exceeds a configured parsing or review budget."""


_DOCX_REQUIRED_ENTRIES = {"[Content_Types].xml", "word/document.xml"}
_DOCX_MAX_UNCOMPRESSED_BYTES = 100 * 1024 * 1024


# --------------------------------------------------------------------------- #
# 文本抽取
# --------------------------------------------------------------------------- #
def extract_text(file_path: str | Path) -> str:
    """按扩展名分派到对应的抽取器,返回规整后的全文。"""
    path = Path(file_path)
    suffix = path.suffix.lower()

    try:
        if suffix == ".pdf":
            text = _extract_pdf(path)
        elif suffix == ".docx":
            text = _extract_docx(path)
        elif suffix in (".txt", ".md"):
            text = _decode_text(path.read_bytes())
        else:
            raise ContractParseError(f"不支持的文件类型: {suffix}")
    except ContractParseError:
        raise
    except Exception as exc:
        raise ContractParseError(f"合同文件无法解析: {suffix}") from exc

    return _normalize_and_validate(text)


def extract_text_from_bytes(data: bytes, filename: str) -> str:
    """从字节流抽取(用于 API 上传场景,避免落盘)。"""
    suffix = Path(filename).suffix.lower()

    try:
        if suffix == ".pdf":
            text = _extract_pdf_bytes_isolated(data)
        elif suffix == ".docx":
            validate_docx_package(data)
            text = _extract_docx_bytes_isolated(data)
        elif suffix in (".txt", ".md"):
            text = _decode_text(data)
        else:
            raise ContractParseError(f"不支持的文件类型: {suffix}")
    except ContractParseError:
        raise
    except Exception as exc:
        raise ContractParseError(f"合同文件无法解析: {suffix}") from exc

    return _normalize_and_validate(text)


def _extract_pdf(path: Path) -> str:
    return _extract_pdf_bytes_isolated(path.read_bytes())


def _extract_pdf_bytes_isolated(data: bytes) -> str:
    """Parse untrusted PDF bytes in a killable subprocess.

    PDF libraries can spend substantial CPU or memory on malformed files. A
    subprocess gives the API/worker a hard wall-clock boundary and keeps a
    failed parser from poisoning the host process.
    """
    try:
        completed = subprocess.run(
            [sys.executable, "-m", "app.pdf_extract_worker"],
            input=data,
            capture_output=True,
            timeout=settings.pdf_parse_timeout_seconds,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise ContractLimitError("PDF 解析超时") from exc
    if completed.returncode == 2:
        raise ContractLimitError("PDF 解析超出资源限制")
    if completed.returncode != 0:
        raise ContractParseError("PDF 文件无法解析")
    try:
        return completed.stdout.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ContractParseError("PDF 解析结果编码无效") from exc


def _extract_pdf_bytes(data: bytes) -> str:
    """Worker-only PDF extraction implementation."""
    import pdfplumber

    parts: list[str] = []
    extracted_chars = 0
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        _validate_pdf_page_count(len(pdf.pages))
        for page in pdf.pages:
            page_text = page.extract_text() or ""
            extracted_chars += len(page_text)
            if extracted_chars > settings.max_extracted_chars:
                raise ContractLimitError("PDF 提取文本超过字符上限")
            parts.append(page_text)
    return "\n".join(parts)


def _extract_docx(path: Path) -> str:
    return _extract_docx_bytes_isolated(path.read_bytes())


def _extract_docx_bytes_isolated(data: bytes) -> str:
    try:
        completed = subprocess.run(
            [sys.executable, "-m", "app.docx_extract_worker"],
            input=data,
            capture_output=True,
            timeout=settings.pdf_parse_timeout_seconds,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise ContractLimitError("DOCX 解析超时") from exc
    if completed.returncode == 2:
        raise ContractLimitError("DOCX 解析超出资源限制")
    if completed.returncode != 0:
        raise ContractParseError("DOCX 文件无法解析")
    try:
        return completed.stdout.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ContractParseError("DOCX 解析结果编码无效") from exc


def _extract_docx_bytes(data: bytes) -> str:
    """Worker-only DOCX extraction implementation."""
    import docx

    validate_docx_package(data)
    document = docx.Document(io.BytesIO(data))
    return _docx_text(document)


def validate_docx_package(data: bytes, *, max_bytes: int | None = None) -> None:
    """Validate DOCX zip metadata before any XML library opens the package.

    This is intentionally part of the parser boundary because evaluation and
    script entrypoints can bypass the HTTP upload validator.
    """
    if max_bytes is None:
        max_bytes = max(0, settings.max_upload_mb) * 1024 * 1024
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            entries = archive.infolist()
            if len(entries) > settings.max_docx_entries:
                raise ContractLimitError("DOCX 文件条目数量过多")
            names = {item.filename for item in entries}
            if not _DOCX_REQUIRED_ENTRIES.issubset(names):
                raise ContractParseError("文件内容不是有效的 DOCX")
            expanded_limit = min(
                _DOCX_MAX_UNCOMPRESSED_BYTES,
                max(10 * 1024 * 1024, max_bytes * 20),
            )
            expanded_bytes = sum(item.file_size for item in entries)
            compressed_bytes = sum(item.compress_size for item in entries)
            if expanded_bytes > expanded_limit:
                raise ContractLimitError("DOCX 解压后内容过大")
            compression_ratio = expanded_bytes / max(1, compressed_bytes)
            if compression_ratio > settings.max_docx_compression_ratio:
                raise ContractLimitError("DOCX 压缩比超过安全上限")
    except zipfile.BadZipFile as exc:
        raise ContractParseError("文件内容不是有效的 DOCX") from exc


def _docx_text(document) -> str:
    parts = [paragraph.text for paragraph in document.paragraphs if paragraph.text.strip()]
    for table in document.tables:
        for row in table.rows:
            cells = [cell.text.strip() for cell in row.cells if cell.text.strip()]
            if cells:
                parts.append("\t".join(cells))
    seen_sections: set[str] = set()
    for section in document.sections:
        for container in (section.header, section.footer):
            text = "\n".join(p.text for p in container.paragraphs if p.text.strip())
            if text and text not in seen_sections:
                seen_sections.add(text)
                parts.append(text)
    return "\n".join(parts)


def _decode_text(data: bytes) -> str:
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return _validate_decoded_text(data.decode("utf-16"))
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            return _validate_decoded_text(data.decode(encoding))
        except UnicodeDecodeError:
            continue
    return _validate_decoded_text(data.decode("utf-8", errors="replace"))


def _validate_decoded_text(text: str) -> str:
    if not text:
        return text
    if any(
        character in {"\ufffd", "\x00"}
        or (ord(character) < 32 and character not in "\t\n\r")
        or 127 <= ord(character) <= 159
        for character in text
    ):
        raise ContractParseError("文本编码异常或包含二进制控制字符")
    return text


def _normalize(text: str) -> str:
    """规整文本:统一换行、去除多余空白,但保留段落结构。"""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    # 合并 3 个以上连续空行为 2 个(保留段落分隔)
    text = re.sub(r"\n{3,}", "\n\n", text)
    # 去除行尾空白
    text = "\n".join(line.rstrip() for line in text.split("\n"))
    return text.strip()


def _normalize_and_validate(text: str) -> str:
    normalized = _normalize(text)
    if len(normalized) > settings.max_extracted_chars:
        raise ContractLimitError(
            f"合同抽取文本超过字符上限 {settings.max_extracted_chars}"
        )
    return normalized


def _validate_pdf_page_count(page_count: int) -> None:
    if page_count > settings.max_pdf_pages:
        raise ContractLimitError(
            f"PDF 页数 {page_count} 超过上限 {settings.max_pdf_pages}"
        )


# --------------------------------------------------------------------------- #
# 条款切分
# --------------------------------------------------------------------------- #
# 中文合同条款编号常见形态:
#   第一条 / 第1条 / 第 十二 条          —— 主条款(primary)
#   一、  二、                            —— 顶层中文序号
#   1. / 1、/ （1）                       —— 子项或无 第X条 结构时的顶层序号
_PRIMARY_HEADING_PATTERN = r"第\s*[一二三四五六七八九十百零〇\d]+\s*条"
_CLAUSE_HEADING_PATTERNS = [
    _PRIMARY_HEADING_PATTERN,                        # 第X条
    r"^[一二三四五六七八九十]+[、.．]",              # 一、
    r"^\d+[、.．](?!\d)\s*",                         # 1. / 1、(排除「1.5万元」这类小数)
    r"^（\s*\d+\s*）",                               # （1）
    r"^\(\s*\d+\s*\)",                               # (1)
]

# 用于识别一行是否为条款起始的组合正则(行首匹配)
_HEADING_RE = re.compile(
    "|".join(f"(?:{p})" for p in _CLAUSE_HEADING_PATTERNS),
    re.MULTILINE,
)
_PRIMARY_HEADING_RE = re.compile(_PRIMARY_HEADING_PATTERN)

# 无结构兜底切分的单条款长度上限:超长条款会让「每规则至多一条发现」失真,
# 也会放大 LLM 单次调用体积;超限后按句子边界继续切。
_MAX_CLAUSE_CHARS = 1500


def split_clauses(full_text: str) -> list[Clause]:
    """
    将全文切分为条款。

    返回的每个 Clause 都带准确的 char_start/char_end(相对 full_text),
    保证 full_text[char_start:char_end] == clause.text 对应片段。

    两级切分:文档存在「第X条」主结构时只按第X条切分,子项(1./（1）/一、)
    保留在父条款文本内——避免标题与正文分家、子项脱离父语境导致邻近窗口
    跨不过编号边界而漏检。没有第X条结构时退回原有的编号/段落切分。
    """
    if not full_text.strip():
        return []

    primary = _find_clause_boundaries(full_text, primary_only=True)
    if len(primary) >= 2:
        clauses = _split_by_boundaries(full_text, primary)
    else:
        # 找到所有条款起始位置(行首命中编号模式)
        boundaries = _find_clause_boundaries(full_text)
        if len(boundaries) >= 2:
            clauses = _split_by_boundaries(full_text, boundaries)
        else:
            # 没识别到合同编号结构 → 按段落兜底
            clauses = _split_by_paragraph(full_text)

    clauses = _enforce_clause_length(full_text, clauses)
    if len(clauses) > settings.max_contract_clauses:
        raise ContractLimitError(
            f"合同条款数 {len(clauses)} 超过上限 {settings.max_contract_clauses}"
        )

    logger.info("条款切分完成: 共 %d 条", len(clauses))
    return clauses


def _find_clause_boundaries(full_text: str, *, primary_only: bool = False) -> list[int]:
    """返回所有条款起始的字符偏移(行首命中编号模式的位置)。"""
    heading_re = _PRIMARY_HEADING_RE if primary_only else _HEADING_RE
    positions: list[int] = []
    for line_match in re.finditer(r"^.*$", full_text, re.MULTILINE):
        line = line_match.group()
        stripped = line.lstrip()
        if not stripped:
            continue
        # 计算该行去掉前导空白后的起点
        lead = len(line) - len(stripped)
        start = line_match.start() + lead
        if heading_re.match(stripped):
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
    """兜底:按空行分段;超长段落按句子边界继续切,避免单一巨型条款。"""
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
        if len(stripped) <= _MAX_CLAUSE_CHARS:
            clauses.append(_make_clause(len(clauses), stripped, full_text, start, end))
        else:
            for local_start, chunk in _split_long_text(stripped):
                lead = len(chunk) - len(chunk.lstrip())
                trimmed = chunk.strip()
                if not trimmed:
                    continue
                chunk_start = start + local_start + lead
                clauses.append(
                    _make_clause(
                        len(clauses),
                        trimmed,
                        full_text,
                        chunk_start,
                        chunk_start + len(trimmed),
                    )
                )
        cursor = end
    return clauses


_SENTENCE_CHUNK_BREAKS = "。；;！!？?\n"


def _split_long_text(text: str) -> list[tuple[int, str]]:
    """Split text into hard-bounded chunks, preferring sentence boundaries."""
    chunks: list[tuple[int, str]] = []
    start = 0
    while len(text) - start > _MAX_CLAUSE_CHARS:
        hard_end = start + _MAX_CLAUSE_CHARS
        boundary = max(text.rfind(char, start, hard_end) for char in _SENTENCE_CHUNK_BREAKS)
        end = boundary + 1 if boundary >= start else hard_end
        chunks.append((start, text[start:end]))
        start = end
    if start < len(text):
        chunks.append((start, text[start:]))
    return chunks


def _enforce_clause_length(full_text: str, clauses: list[Clause]) -> list[Clause]:
    """Apply the clause-size invariant after every structural split strategy."""
    bounded: list[Clause] = []
    for clause in clauses:
        chunks = (
            [(0, clause.text)]
            if len(clause.text) <= _MAX_CLAUSE_CHARS
            else _split_long_text(clause.text)
        )
        for local_start, chunk in chunks:
            stripped = chunk.strip()
            if not stripped:
                continue
            leading = len(chunk) - len(chunk.lstrip())
            start = clause.char_start + local_start + leading
            bounded.append(
                _make_clause(
                    len(bounded),
                    stripped,
                    full_text,
                    start,
                    start + len(stripped),
                )
            )
    return bounded


def _make_clause(
    index: int, text: str, full_text: str, raw_start: int, raw_end: int
) -> Clause:
    """构造 Clause,修正偏移量使其精确对应 strip 后的 text。"""
    # raw 区间可能含前后空白;重新定位 text 在 full_text 中的精确位置
    relative_start = full_text[raw_start:raw_end].find(text)
    start = raw_start + relative_start if relative_start >= 0 else raw_start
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
