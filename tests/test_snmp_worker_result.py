"""Untrusted child JSON must not bypass the public result contract."""

import json
from dataclasses import asdict, replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from network_monitoring.application.snmp import COLUMNS, UPTIME, SnmpConfig, SnmpStatus
from network_monitoring.infrastructure.snmp import SnmpAdapter


def config():
    return SnmpConfig("127.0.0.1", "private-test-token", (2, 7))


def payload():
    return {
        "status": "SUCCESS", "uptime_ticks": 2**32 - 1,
        "interfaces": {str(i): {"ifDescr": f"interface {i}", "ifOperStatus": 1,
                               "ifHCInOctets": 0, "ifHCOutOctets": 2**64 - 1,
                               "ifAdminStatus": 1} for i in (2, 7)},
        "unsupported": [], "detail": "",
    }


def probe(data, settings=None):
    runner = Mock(return_value=SimpleNamespace(returncode=0, stdout=json.dumps(data)))
    return SnmpAdapter(runner).probe(settings or config())


def test_valid_schema_preserves_indices_and_tuple_contract():
    result = probe(payload())
    assert result.status == SnmpStatus.SUCCESS
    assert set(result.interfaces) == {"2", "7"}
    assert result.interfaces["7"]["ifHCOutOctets"] == 2**64 - 1
    assert result.unsupported == ()


@pytest.mark.parametrize("path,value", [
    (("status",), "UNKNOWN"), (("status",), None), (("status",), {}),
    (("uptime_ticks",), True), (("uptime_ticks",), -1), (("uptime_ticks",), 2**32),
    (("uptime_ticks",), 1.0), (("uptime_ticks",), "123"),
    (("interfaces",), []), (("interfaces",), {"02": {}}),
    (("interfaces",), {"2": {}}), (("interfaces", "2"), []),
    (("interfaces", "2", "ifDescr"), 12),
    (("interfaces", "2", "ifDescr"), {"private-test-token": ["private-test-token"]}),
    (("interfaces", "2", "ifOperStatus"), 0),
    (("interfaces", "2", "ifOperStatus"), 8),
    (("interfaces", "2", "ifOperStatus"), True),
    (("interfaces", "2", "ifHCInOctets"), -1),
    (("interfaces", "2", "ifHCOutOctets"), 2**64),
    (("interfaces", "2", "ifHCInOctets"), 1.5),
    (("interfaces", "2", "ifHCInOctets"), False),
    (("unsupported",), None), (("unsupported",), "1.2.3"),
    (("unsupported",), [3]), (("unsupported",), [{}]),
    (("unsupported",), ["1.2.3"]),
    (("unsupported",), [UPTIME, UPTIME]),
    (("unsupported",), [COLUMNS["ifDescr"] + ".02"]),
    (("detail",), 1), (("detail",), {"private-test-token": "private-test-token"}),
])
def test_invalid_worker_fields_are_safe_execution_errors(path, value):
    data = payload()
    parent = data
    for key in path[:-1]:
        parent = parent[key]
    parent[path[-1]] = value
    result = probe(data)
    assert result.status == SnmpStatus.EXECUTION_ERROR
    assert result.interfaces == {}
    assert config().community not in repr(result)


@pytest.mark.parametrize("field", list(payload()))
def test_missing_required_fields_rejected(field):
    data = payload()
    del data[field]
    assert probe(data).status == SnmpStatus.EXECUTION_ERROR


@pytest.mark.parametrize("level", ["top", "index", "field", "nested"])
@pytest.mark.parametrize("secret", ['密碼🔐é', 'q"\\\n.*[]$', 'private-test-token'])
def test_secret_in_unapproved_keys_or_nested_values_cannot_escape(level, secret):
    data = payload()
    malicious = {secret: [{"nested": secret}]}
    if level == "top":
        data[secret] = malicious
    elif level == "index":
        data["interfaces"][secret] = malicious
    elif level == "field":
        data["interfaces"]["2"][secret] = malicious
    else:
        data["interfaces"]["7"]["ifDescr"] = malicious
    result = probe(data, replace(config(), community=secret))
    assert result.status == SnmpStatus.EXECUTION_ERROR
    assert secret not in json.dumps(asdict(result), ensure_ascii=False)


@pytest.mark.parametrize("secret", ['密碼🔐é', 'q"\\\n.*[]$', 'private-test-token'])
def test_free_text_redacted_after_json_unescaping(secret):
    data = payload()
    data["interfaces"]["2"]["ifDescr"] = f"prefix {secret} {secret} suffix"
    data["detail"] = "diagnostic " + secret
    result = probe(data, replace(config(), community=secret))
    assert result.status == SnmpStatus.SUCCESS
    assert secret not in json.dumps(asdict(result), ensure_ascii=False)
    assert set(result.interfaces) == {"2", "7"}
    assert "[REDACTED]" in result.interfaces["2"]["ifDescr"]


def test_numeric_community_does_not_rename_legitimate_interface_index():
    data = payload()
    data["interfaces"]["2"]["ifDescr"] = "secret 2"
    result = probe(data, replace(config(), community="2"))
    assert result.status == SnmpStatus.SUCCESS
    assert set(result.interfaces) == {"2", "7"}
    assert result.interfaces["2"]["ifDescr"] == "secret [REDACTED]"


def test_missing_values_and_unsupported_oids_must_agree():
    data = payload()
    data["uptime_ticks"] = None
    data["interfaces"]["7"]["ifHCInOctets"] = None
    assert probe(data).status == SnmpStatus.EXECUTION_ERROR
    data["unsupported"] = [UPTIME, COLUMNS["ifHCInOctets"] + ".7"]
    result = probe(data)
    assert result.status == SnmpStatus.SUCCESS
    assert result.unsupported == tuple(data["unsupported"])


@pytest.mark.parametrize("status", [status.value for status in SnmpStatus if status != SnmpStatus.SUCCESS])
def test_failure_status_requires_empty_measurements_and_stays_snmp_only(status):
    data = payload()
    data["status"] = status
    assert probe(data).status == SnmpStatus.EXECUTION_ERROR
    data.update(uptime_ticks=None, interfaces={}, unsupported=[])
    assert probe(data).status == SnmpStatus(status)


@pytest.mark.parametrize("data", [None, [], 1, "private-test-token"])
def test_nonobject_worker_json_rejected(data):
    assert probe(data).status == SnmpStatus.EXECUTION_ERROR


def test_duplicate_json_keys_rejected_without_output_echo():
    runner = Mock(return_value=SimpleNamespace(returncode=0,
        stdout='{"detail":"private-test-token","detail":"hidden"}'))
    result = SnmpAdapter(runner).probe(config())
    assert result.status == SnmpStatus.EXECUTION_ERROR
    assert config().community not in repr(result)
