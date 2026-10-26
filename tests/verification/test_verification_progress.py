import json
import threading
from http.server import ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest
from test_durable_analysis import Provider

from app.verification.adjudication import AdjudicationConfig
from app.verification.baseline import RunConfig
from eval.contract_nli.prepare import write_split
from eval.contract_nli.run_durable_repeated import run_repeated
from scripts.serve_verification_progress import handler, progress


@pytest.fixture
def paths(dataset, tmp_path):
    write_split(tmp_path, "data", dataset)
    return tmp_path / "data", tmp_path / "batch"


def run(paths, provider):
    return run_repeated(
        paths[0],
        paths[1],
        provider=provider,
        public_provider={},
        config=RunConfig(concurrency=1, max_rate_limit_events=1),
        settings=AdjudicationConfig(),
        document_ids=("1",),
        repeats=2,
    )


def test_monitor_preserves_artifacts_and_does_not_read_gold_or_text(paths):
    provider = Provider(fail_at=8)
    run(paths, provider)
    (paths[0] / "gold.jsonl").unlink()
    before = {p: p.read_bytes() for p in paths[1].rglob("*") if p.is_file()}
    snapshot = progress(paths[1])
    assert before == {p: p.read_bytes() for p in paths[1].rglob("*") if p.is_file()}
    assert provider.calls == 8
    assert snapshot["received_requests"] == 8
    assert snapshot["unknown_usage_requests"] == 1
    assert snapshot["report_ready"] is False
    assert snapshot["repeats"][1]["arms"] == {}
    self = snapshot["repeats"][0]["arms"]["self"]
    assert self["provider_errors"] == {"HTTP_429": 1}
    assert self["abort"] == "RATE_LIMIT_CIRCUIT_OPEN"
    assert self["case_statuses"] == {"failed": 1}
    payload = json.dumps(snapshot)
    assert "Staff may read" not in payload
    assert "Entailment" not in payload
    assert "transcript" not in payload


def test_monitor_does_not_replay_or_mark_inflight_as_usage_unknown(paths):
    class Crash(Provider):
        def complete(self, *args, **kwargs):
            if self.calls == 2:
                raise KeyboardInterrupt()
            return super().complete(*args, **kwargs)

    provider = Crash()
    with pytest.raises(KeyboardInterrupt):
        run(paths, provider)
    snapshot = progress(paths[1])
    assert snapshot["status"] == "interrupted"
    assert snapshot["inflight_requests"] == 1
    assert snapshot["unknown_usage_requests"] == 0
    assert snapshot["received_requests"] == 2
    assert provider.calls == 2
    assert not (paths[1] / "repeat-2").exists()


def test_http_serves_only_local_fixed_read_only_routes(paths):
    provider = Provider(fail_at=8)
    run(paths, provider)
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler(paths[1]))
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    origin = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        with urlopen(origin + "/api/progress", timeout=3) as response:
            assert response.headers["Cache-Control"] == "no-store"
            assert json.load(response)["received_requests"] == 8
        with urlopen(origin, timeout=3) as response:
            assert "配对评测采集进度" in response.read().decode()
        for request, status in (
            (Request(origin + "/plan.json"), 404),
            (Request(origin, headers={"Host": "untrusted.example"}), 403),
            (Request(origin + "/api/progress", method="POST"), 501),
        ):
            with pytest.raises(HTTPError) as error:
                urlopen(request, timeout=3)
            assert error.value.code == status
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=3)
    assert provider.calls == 8
