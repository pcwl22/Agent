"""统一日志配置。"""
import logging
import json
import sys
from datetime import datetime, timezone

from app.config import settings
from app.request_context import get_request_id

_configured = False
_record_factory_installed = False


class _JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "timestamp": datetime.fromtimestamp(record.created, timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "request_id": getattr(record, "request_id", "-"),
            "message": record.getMessage(),
        }
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def get_logger(name: str) -> logging.Logger:
    global _configured, _record_factory_installed
    if not _record_factory_installed:
        original_factory = logging.getLogRecordFactory()

        def record_factory(*args, **kwargs):
            record = original_factory(*args, **kwargs)
            record.request_id = get_request_id()
            return record

        logging.setLogRecordFactory(record_factory)
        _record_factory_installed = True
    if not _configured:
        level = getattr(logging, settings.log_level.upper(), logging.INFO)
        if settings.log_format.strip().lower() == "json":
            handler = logging.StreamHandler(sys.stdout)
            handler.setFormatter(_JsonFormatter())
            logging.basicConfig(level=level, handlers=[handler])
        else:
            logging.basicConfig(
                level=level,
                format="%(asctime)s | %(levelname)-7s | %(name)s | request_id=%(request_id)s | %(message)s",
                stream=sys.stdout,
            )
        _configured = True
    return logging.getLogger(name)
