"""The dev extra must declare protocol test libraries, not depend on manual fixes."""

from importlib import import_module
from importlib.metadata import requires

from packaging.requirements import Requirement


def test_clean_dev_contract_includes_protocol_test_dependencies():
    dependencies = [Requirement(item) for item in requires("network-monitoring")]
    for name in ("pysnmp", "icmplib"):
        assert any(item.name == name and item.marker is not None
                   and item.marker.evaluate({"extra": "dev", "sys_platform": "win32"})
                   and item.marker.evaluate({"extra": "dev", "sys_platform": "linux"})
                   for item in dependencies), f"dev extra must install {name} on both platforms"
        import_module(name)  # Missing modules fail, rather than silently skip inspection tests.


def test_operational_linux_icmp_is_a_runtime_dependency():
    dependencies=[Requirement(item) for item in requires('network-monitoring')]
    assert any(item.name=='icmplib' and item.marker is not None
        and item.marker.evaluate({'extra':'','sys_platform':'linux'})
        and not item.marker.evaluate({'extra':'','sys_platform':'win32'}) for item in dependencies)
