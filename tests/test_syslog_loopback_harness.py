"""Verify harness acceptance without relying on real UDP loss."""

import importlib.util
from pathlib import Path
from unittest.mock import Mock

import pytest


def load_harness():
    path = Path(__file__).resolve().parents[1] / "scripts" / "check_syslog_loopback.py"
    spec = importlib.util.spec_from_file_location("syslog_loopback_harness", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("changes", [
    {"received": 99, "accepted": 99, "unobserved": 1},
    {"received": 99}, {"accepted": 99}, {"rejected": 1},
    {"malformed": 1}, {"unobserved": 1}, {"send_elapsed_s": 10},
    {"send_elapsed_s": 10.01},
])
def test_burst_check_rejects_failed_observation(monkeypatch, changes):
    harness = load_harness()
    mixed = dict(received=7, accepted=4, rejected=3, malformed=2)
    burst = dict(received=100, accepted=100, rejected=0, malformed=0,
                 unobserved=0, send_elapsed_s=0.01)
    burst.update(changes)
    observe = Mock(side_effect=[mixed, burst])
    monkeypatch.setattr(harness, "observe", observe)
    with pytest.raises(RuntimeError):
        harness.main()
    assert observe.call_count == 2


def test_complete_burst_passes(monkeypatch):
    harness = load_harness()
    monkeypatch.setattr(harness, "observe", Mock(side_effect=[
        dict(received=7, accepted=4, rejected=3, malformed=2),
        dict(received=100, accepted=100, rejected=0, malformed=0,
             unobserved=0, send_elapsed_s=9.9999),
    ]))
    harness.main()
