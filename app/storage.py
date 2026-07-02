"""Persistent report storage.

MVP used an in-memory dict, which loses reports on restart. This JSON-backed
store is intentionally small and boring: one report per file, atomic replace on
write, and Pydantic validation on load.
"""
from __future__ import annotations

import json
import re
import tempfile
from pathlib import Path

from app.logger import get_logger
from app.models import ReviewReport

logger = get_logger(__name__)


class JsonReportStore:
    """File-backed report store for production-friendly persistence."""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)

    def save(self, report: ReviewReport) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        target = self._path(report.report_id)
        payload = report.model_dump_json(indent=2)

        with tempfile.NamedTemporaryFile(
            "w",
            encoding="utf-8",
            dir=self.root,
            delete=False,
            prefix=f".{target.stem}.",
            suffix=".tmp",
        ) as tmp:
            tmp.write(payload)
            tmp_path = Path(tmp.name)

        tmp_path.replace(target)
        logger.info("报告已持久化: %s", target)

    def get(self, report_id: str) -> ReviewReport | None:
        path = self._path(report_id)
        if not path.exists():
            return None
        try:
            return ReviewReport.model_validate_json(path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            logger.exception("报告读取失败: %s", path)
            return None

    def list(self) -> list[ReviewReport]:
        if not self.root.exists():
            return []
        reports: list[ReviewReport] = []
        for path in sorted(self.root.glob("*.json")):
            try:
                reports.append(
                    ReviewReport.model_validate_json(path.read_text(encoding="utf-8"))
                )
            except Exception:  # noqa: BLE001
                logger.exception("跳过损坏报告文件: %s", path)
        return sorted(reports, key=lambda r: r.created_at, reverse=True)

    def delete(self, report_id: str) -> bool:
        path = self._path(report_id)
        if not path.exists():
            return False
        path.unlink()
        logger.info("报告已删除: %s", path)
        return True

    def _path(self, report_id: str) -> Path:
        safe = re.sub(r"[^A-Za-z0-9_.-]", "_", report_id).strip("._")
        if not safe:
            safe = "report"
        return self.root / f"{safe}.json"
