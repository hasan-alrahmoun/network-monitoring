import asyncio
import json
import subprocess
import sys
import time
from dataclasses import asdict, replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from pysnmp.proto import errind, rfc1902, rfc1905

from network_monitoring.application.snmp import SnmpConfig, SnmpStatus, requested_oids
from network_monitoring.infrastructure.snmp import SnmpAdapter
from network_monitoring.infrastructure.snmp_worker import decode_response, exchange


def configuration():
    return SnmpConfig("127.0.0.1", "unit-test-private-token", (2, 7))


def bindings(config):
    values = [rfc1902.TimeTicks(123)]
    for index in config.indices:
        values.extend([rfc1902.OctetString(f"interface-{index}"), rfc1902.Integer32(1),
                       rfc1902.Counter64(2**40 + index), rfc1902.Counter64(2**41 + index),
                       rfc1902.Integer32(1)])
    return list(zip(requested_oids(config), values))


def test_success_and_interface_association():
    config = configuration()
    result = decode_response(config, None, 0, 0, bindings(config))
    assert result.status == SnmpStatus.SUCCESS
    assert result.uptime_ticks == 123
    assert result.interfaces["7"]["ifDescr"] == "interface-7"
    assert result.interfaces["2"]["ifHCInOctets"] == 2**40 + 2
    assert result.interfaces["7"]["ifHCOutOctets"] == 2**41 + 7


@pytest.mark.parametrize("missing", [rfc1905.NoSuchObject(), rfc1905.NoSuchInstance()])
def test_unsupported_counter_is_not_zero_or_failure(missing):
    config = configuration()
    response = bindings(config)
    response[3] = (response[3][0], missing)
    result = decode_response(config, None, 0, 0, response)
    assert result.status == SnmpStatus.SUCCESS
    assert result.interfaces["2"]["ifHCInOctets"] is None
    assert response[3][0] in result.unsupported


@pytest.mark.parametrize("kind", ["count", "oid", "type", "range", "end-of-mib"])
def test_malformed_responses(kind):
    config = configuration()
    response = bindings(config)
    if kind == "count":
        response.pop()
    elif kind == "oid":
        response[0] = ("1.2.3", response[0][1])
    elif kind == "type":
        response[0] = (response[0][0], rfc1902.OctetString("invalid"))
    elif kind == "range":
        response[2] = (response[2][0], rfc1902.Integer32(99))
    else:
        response[0] = (response[0][0], rfc1905.EndOfMibView())
    assert decode_response(config, None, 0, 0, response).status == SnmpStatus.MALFORMED_RESPONSE


@pytest.mark.parametrize("indication,status,expected", [
    (errind.requestTimedOut, 0, SnmpStatus.REQUEST_TIMEOUT),
    (errind.authenticationFailure, 0, SnmpStatus.AUTH_ERROR),
    (None, 16, SnmpStatus.AUTH_ERROR), (None, 6, SnmpStatus.AUTH_ERROR),
    (None, 5, SnmpStatus.AGENT_ERROR),
    (errind.parseError, 0, SnmpStatus.MALFORMED_RESPONSE),
    (errind.invalidMsg, 0, SnmpStatus.MALFORMED_RESPONSE),
])
def test_failure_classification(indication, status, expected):
    assert decode_response(configuration(), indication, status, 0, []).status == expected


@pytest.mark.parametrize("changes", [dict(target="hostname"), dict(port=0), dict(port=65536),
    dict(community=""), dict(indices=(0,)), dict(indices=(2, 2)), dict(timeout=float("nan")),
    dict(total_timeout=0), dict(target="224.0.0.1")])
def test_invalid_configuration_never_starts_worker(changes):
    runner = Mock()
    assert SnmpAdapter(runner).probe(replace(configuration(), **changes)).status == SnmpStatus.EXECUTION_ERROR
    runner.assert_not_called()


def test_secret_redaction_and_safe_transport():
    config = configuration()
    result = decode_response(config, None, 0, 0, bindings(config))
    result.interfaces["2"]["ifDescr"] = "agent echoed " + config.community
    runner = Mock(return_value=SimpleNamespace(returncode=0, stdout=json.dumps(asdict(result))))
    safe = SnmpAdapter(runner).probe(config)
    assert config.community not in repr(config)
    assert config.community not in json.dumps(asdict(safe))
    command = runner.call_args.args[0]
    assert config.community not in " ".join(command)
    assert json.loads(runner.call_args.kwargs["input"])["community"] == config.community
    assert runner.call_args.kwargs["timeout"] == 6


@pytest.mark.parametrize("error", [OSError("unit-test-private-token"),
    subprocess.TimeoutExpired("unit-test-private-token", 6, output="unit-test-private-token")])
def test_exceptions_do_not_expose_secret(error):
    result = SnmpAdapter(Mock(side_effect=error)).probe(configuration())
    assert result.status == SnmpStatus.EXECUTION_ERROR
    assert configuration().community not in repr(result)


def test_total_deadline_kills_stalled_real_child():
    def stalled(command, **kwargs):
        # Real subprocess termination, without any SNMP traffic.
        return subprocess.run([sys.executable, "-c", "import time; time.sleep(30)"], **kwargs)
    started = time.monotonic()
    result = SnmpAdapter(stalled).probe(replace(configuration(), total_timeout=0.2))
    assert result.status == SnmpStatus.EXECUTION_ERROR
    assert "deadline" in result.detail
    elapsed = time.monotonic() - started
    assert elapsed < 3  # Windows process creation/termination allowance
    print(f"Stalled child: budget=0.2s, observed={elapsed:.4f}s, status={result.status}")


def test_pysnmp_get_configuration_and_retry_limit(monkeypatch):
    import pysnmp.hlapi.v3arch.asyncio as api
    config = configuration()
    engine = Mock()
    target = SimpleNamespace(timeout=2, retries=1)
    create = AsyncMock(return_value=target)
    get = AsyncMock(return_value=(errind.requestTimedOut, 0, 0, []))
    monkeypatch.setattr(api, "SnmpEngine", Mock(return_value=engine))
    monkeypatch.setattr(api.UdpTransportTarget, "create", create)
    monkeypatch.setattr(api, "get_cmd", get)
    result = asyncio.run(exchange(config))
    assert result.status == SnmpStatus.REQUEST_TIMEOUT
    create.assert_awaited_once_with(("127.0.0.1", 161), timeout=2.0, retries=1)
    assert get.call_args.args[1].message_processing_model == 1
    assert get.call_args.kwargs == {"lookupMib": False}
    engine.close_dispatcher.assert_called_once()


def test_installed_pysnmp_performs_only_one_retry():
    from pysnmp.entity.rfc3413.cmdgen import GetCommandGenerator
    generator = GetCommandGenerator()
    engine = Mock()
    engine.message_dispatcher.send_pdu.return_value = 2
    callback = Mock()
    # Seed the real command generator's pending initial request, then deliver
    # two simulated timer expirations to its actual retry implementation.
    pending = ("domain", "address", 1, 2, "security", 1, b"", b"", 1,
               "request-pdu", 2, 1, 0, 0)
    generator._CommandGenerator__pendingReqs[1] = pending
    context = (123, callback, None)
    args = (engine, 1, 2, "security", 1, b"", b"", 1, None,
            {"errorIndication": errind.requestTimedOut})
    generator.process_response_pdu(*args, 1, context)
    engine.message_dispatcher.send_pdu.assert_called_once()
    callback.assert_not_called()
    generator.process_response_pdu(*args, 2, context)
    assert engine.message_dispatcher.send_pdu.call_count == 1
    callback.assert_called_once()
    assert callback.call_args.args[2] == errind.requestTimedOut


def test_real_worker_invalid_config_does_not_leak_secret():
    config = replace(configuration(), port=0)
    completed = subprocess.run(
        [sys.executable, "-m", "network_monitoring.infrastructure.snmp_worker"],
        input=json.dumps(asdict(config)), text=True, capture_output=True, timeout=6,
    )
    assert completed.returncode == 0
    assert json.loads(completed.stdout)["status"] == "EXECUTION_ERROR"
    assert config.community not in completed.stdout + completed.stderr


def test_broken_varbind_structure_is_malformed():
    response = bindings(configuration())
    response[0] = ("broken",)
    assert decode_response(configuration(), None, 0, 0, response).status == SnmpStatus.MALFORMED_RESPONSE


@pytest.mark.parametrize("completed", [SimpleNamespace(returncode=1, stdout="", stderr="unit-test-private-token"),
    SimpleNamespace(returncode=0, stdout="not JSON: unit-test-private-token")])
def test_worker_failure_output_is_not_exposed(completed):
    result = SnmpAdapter(Mock(return_value=completed)).probe(configuration())
    assert result.status == SnmpStatus.EXECUTION_ERROR
    assert configuration().community not in repr(result)
