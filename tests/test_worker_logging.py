from __future__ import annotations

from unittest.mock import Mock

from app.config import settings


def test_worker_logs_empty_batches_at_debug(monkeypatch):
    import app.worker as worker

    root_store = object()
    logger = Mock()
    monkeypatch.setattr(worker, "logger", logger)
    monkeypatch.setattr(settings, "worker_tenant_ids", "default")
    monkeypatch.setattr(worker, "get_store", lambda: root_store)
    monkeypatch.setattr(worker, "get_agent_for_tenant", lambda _tenant: object())
    monkeypatch.setattr(worker, "run_queued_jobs_once", lambda *_args, **_kwargs: 0)
    monkeypatch.setattr(worker, "close_store", lambda: None)

    assert worker.main(["--once"]) == 0

    batch_logs = [call for call in logger.info.call_args_list if "批次完成" in str(call)]
    assert batch_logs == []
    assert any("批次完成" in str(call) for call in logger.debug.call_args_list)
