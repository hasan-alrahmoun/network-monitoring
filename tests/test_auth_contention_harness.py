"""Acceptance arithmetic/closed-loop tests; official measurements use real TCP."""
import asyncio
import importlib.util
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location('p6_harness', Path(__file__).resolve().parents[1]/'scripts/check_auth_contention.py')
h = importlib.util.module_from_spec(spec)
spec.loader.exec_module(h)


def good():
    return dict(attempted=1000, completed=1000, timeouts=0, unfinished=0, run_deadline=False,
        overall=dict(p95_ms=250.0, p99_ms=1000.0), busy_503=1, unexpected_failures=0,
        database=dict(invariants_ok=True, integrity=['ok'], foreign_key_violations=0))


def test_exact_policy_and_nearest_rank():
    assert (h.REQUESTS, h.WARMUP, h.CONCURRENCIES, h.REPETITIONS, h.REQUEST_DEADLINE, h.RUN_DEADLINE) == (
        1000, 100, (1, 5, 20), 3, 6, 120)
    assert h.percentiles(list(range(1, 1001))) == dict(p50_ms=500, p95_ms=950, p99_ms=990, max_ms=1000)
    assert h.percentiles([9]) == dict(p50_ms=9, p95_ms=9, p99_ms=9, max_ms=9)
    assert h.percentiles([])['p95_ms'] is None
    assert all(h.gates(good()).values())


def test_native_memory_sampler_handles_platform_pointer_width():
    result = h.memory()
    assert result and result.get('available') is not False
    assert all(type(v) is int and v > 0 for v in result.values())


@pytest.mark.parametrize('change', [
    {'attempted': 999}, {'completed': 999}, {'timeouts': 1}, {'unfinished': 1}, {'run_deadline': True},
    {'overall': dict(p95_ms=250.000001, p99_ms=1000)},
    {'overall': dict(p95_ms=250, p99_ms=1000.000001)},
    {'busy_503': 2}, {'unexpected_failures': 1},
    {'database': dict(invariants_ok=False, integrity=['ok'], foreign_key_violations=0)},
    {'database': dict(invariants_ok=True, integrity=['not ok'], foreign_key_violations=0)},
    {'database': dict(invariants_ok=True, integrity=['ok'], foreign_key_violations=1)},
])
def test_any_gate_miss_fails_without_averaging(change):
    assert not all(h.gates(good() | change).values())


def test_closed_loop_1000_no_retries_and_failed_latencies_retained(monkeypatch):
    counts = [0]*5
    active = [0]*5
    class Stream:
        def get_extra_info(self, key):
            return ('127.0.0.1', 40000)
    class Response:
        http_version = 'HTTP/1.1'
        extensions = {'network_stream': Stream()}
        content = b'{"detail":"service_unavailable"}'
        def __init__(self, status):
            self.status_code = status
        def json(self):
            return {'id': 1}
    class Client:
        def __init__(self, i):
            self.i = i
        async def get(self, url, headers):
            assert url == 'http://127.0.0.1/auth/me'
            active[self.i] += 1
            assert active[self.i] == 1
            counts[self.i] += 1
            await asyncio.sleep(0)
            active[self.i] -= 1
            return Response(503 if self.i == 0 and counts[self.i] == 1 else 200)
    report = asyncio.run(h.load([Client(i) for i in range(5)], 'http://127.0.0.1', ['in-memory-test-value'], [{'id': 1}], 5))
    assert counts == [200]*5
    assert report['attempted'] == report['completed'] == 1000
    assert report['successful'] == 999 and report['statuses'] == {'503': 1, '200': 999}
    assert report['errors'] == {'generic_503': 1}
    assert len(report['records']) == 1000 and report['overall'] == h.percentiles([r[2] for r in report['records']])
    assert report['successful_only'] == h.percentiles([r[2] for r in report['records'] if r[3] == 200])
    assert not report['timeouts'] and not report['unfinished'] and not report['run_deadline']


def test_request_deadline_does_not_retry_or_export_exception(monkeypatch):
    calls = []
    class Client:
        async def get(self, url, headers):
            calls.append(1)
            raise h.httpx.ReadTimeout('sensitive exception must not be exported')
    result = asyncio.run(h.request(Client(), 'http://127.0.0.1', 'in-memory-test-value', {}))
    assert calls == [1] and result[2] == 'request_deadline'
    assert 'sensitive' not in str(result)
