from concurrent.futures import ThreadPoolExecutor

from app.verification import baseline
from app.verification.baseline import Budget, RunConfig, execute_task
from app.verification.provider import ProviderError


class FakeTime:
    def __init__(self):
        self.now = 0
        self.waits = []

    def monotonic(self):
        return self.now

    def wait(self, seconds):
        self.waits.append(seconds)
        self.now += seconds


def test_cooldown_and_pacing_gate_all_reservations(monkeypatch):
    clock = FakeTime()
    monkeypatch.setattr(baseline.time, "monotonic", clock.monotonic)
    budget = Budget(RunConfig(min_request_interval=2, rate_limit_cooldown=30))
    monkeypatch.setattr(budget.stopped, "wait", clock.wait)
    assert budget.reserve(100) == (True, "")
    budget.rate_limited(75)
    assert budget.reserve(100) == (True, "")
    assert clock.now == 75 and budget.calls == 2
    assert budget.reserve(100) == (True, "")
    assert clock.now == 77 and budget.reserved == 300


def test_cooldown_longer_than_deadline_spends_no_more_calls(monkeypatch):
    clock = FakeTime()
    monkeypatch.setattr(baseline.time, "monotonic", clock.monotonic)
    budget = Budget(RunConfig(max_seconds=10))
    monkeypatch.setattr(budget.stopped, "wait", clock.wait)
    assert budget.reserve(100)[0]
    budget.rate_limited(3600)
    assert budget.reserve(100) == (False, "RUN_DEADLINE")
    assert clock.now == 10 and budget.calls == 1 and budget.reserved == 100


def test_rate_limit_circuit_wakes_workers_and_stops_retries():
    budget = Budget(RunConfig())
    budget.rate_limited(3600)
    with ThreadPoolExecutor(max_workers=3) as pool:
        futures = [pool.submit(budget.reserve, 100) for _ in range(3)]
        budget.rate_limited(3600)
        assert all(
            f.result(timeout=2) == (False, "RATE_LIMIT_CIRCUIT_OPEN") for f in futures
        )
    assert budget.calls == 0 and budget.rate_limit_events == 2


def test_static_abort_wakes_cooldown_workers():
    budget = Budget(RunConfig())
    budget.rate_limited(3600)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(budget.reserve, 100)
        budget.abort("HTTP_403")
        assert future.result(timeout=2) == (False, "HTTP_403")
    assert budget.calls == 0


def test_many_queued_tasks_do_not_repeat_limited_provider(dataset):
    class LimitedProvider:
        calls = 0

        def complete(self, *args, **kwargs):
            self.calls += 1
            raise ProviderError("HTTP_429", retryable=True, retry_after=60)

    provider = LimitedProvider()
    config = RunConfig(max_rate_limit_events=1)
    budget = Budget(config)
    rows = [
        execute_task(dataset.inputs[0], provider, config, budget) for _ in range(20)
    ]
    assert provider.calls == 1 and budget.calls == 1
    assert sum(len(row["attempts"]) for row in rows) == 1
    assert all(row["decision"]["status"] == "failed" for row in rows)
    assert rows[0]["attempts"][0]["retry_after_seconds"] == 60
