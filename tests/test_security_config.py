"""P1 configuration validation does not alter the app or trust stores."""

import base64
from dataclasses import replace
import pytest

from network_monitoring.infrastructure.security.config import SecuritySettings, SecurityConfigError


def environment(**changes):
    values = {"NM_AUTH_MODE": "local-development", "NM_AUTH_SECRET": base64.urlsafe_b64encode(bytes(range(32))).decode().rstrip("=")}
    values.update(changes)
    return values


def test_local_settings_and_secret_redaction():
    cfg = SecuritySettings.from_environment(environment())
    assert not cfg.secure_cookie and not cfg.docs_enabled
    assert cfg.session_cookie_name == "nm_session"
    assert cfg.allowed_host == "127.0.0.1:8000"
    assert "secret=" not in repr(cfg)
    assert SecuritySettings.from_environment(environment(NM_AUTH_DOCS="true")).docs_enabled


def test_deployed_settings():
    cfg = SecuritySettings.from_environment(environment(NM_AUTH_MODE="deployed", NM_AUTH_ORIGIN="https://localhost:8443", NM_AUTH_TRUSTED_PROXIES="127.0.0.1"))
    assert cfg.secure_cookie and cfg.session_cookie_name == "__Host-nm_session"
    assert cfg.trusted_proxies == ("127.0.0.1",)


@pytest.mark.parametrize("changes", [
    {"NM_AUTH_MODE": ""}, {"NM_AUTH_SECRET": ""}, {"NM_AUTH_SECRET": "password"},
    {"NM_AUTH_SECRET": "!" * 43}, {"NM_AUTH_SECRET": "A" * 1000},
    {"NM_AUTH_BIND": "0.0.0.0"}, {"NM_AUTH_WORKERS": "2"}, {"WEB_CONCURRENCY": "2"},
    {"NM_AUTH_DOCS": "yes"}, {"NM_AUTH_ORIGIN": "http://example.com"},
    {"NM_AUTH_ORIGIN": "http://user:password@localhost"},
    {"NM_AUTH_ORIGIN": "http://localhost:99999"}, {"NM_AUTH_ORIGIN": "http://localhost/"},
    {"NM_AUTH_ORIGIN": "http://localhost?secret=value"}, {"NM_AUTH_ORIGIN": "http://localhost#x"},
    {"NM_AUTH_ORIGIN": "http://local_host"}, {"NM_AUTH_ORIGIN": "http://localhost\n"},
    {"NM_AUTH_TRUSTED_PROXIES": "*"},
    {"NM_AUTH_MODE": "deployed", "NM_AUTH_ORIGIN": "http://localhost:8443", "NM_AUTH_TRUSTED_PROXIES": "127.0.0.1"},
    {"NM_AUTH_MODE": "deployed", "NM_AUTH_ORIGIN": "https://localhost:8443", "NM_AUTH_DOCS": "true", "NM_AUTH_TRUSTED_PROXIES": "127.0.0.1"},
    {"NM_AUTH_MODE": "deployed", "NM_AUTH_ORIGIN": "https://localhost:8443", "NM_AUTH_TRUSTED_PROXIES": "127.0.0.0/8"},
    {"NM_AUTH_MODE": "deployed", "NM_AUTH_ORIGIN": "https://localhost:8443", "NM_AUTH_TRUSTED_PROXIES": "127.0.0.1,127.0.0.1"},
])
def test_unsafe_configuration_fails_generically(changes):
    with pytest.raises(SecurityConfigError, match="^invalid_security_configuration$"):
        SecuritySettings.from_environment(environment(**changes))


def test_direct_construction_validates_and_no_secret_default():
    with pytest.raises(SecurityConfigError):
        SecuritySettings.from_environment({})
    cfg = SecuritySettings.from_environment(environment())
    for changes in ({"workers": True}, {"secret": b"short"}, {"docs_enabled": 1}, {"trusted_proxies": []}, {"mode": []}):
        with pytest.raises(SecurityConfigError):
            replace(cfg, **changes)


def test_ipv6_proxy_and_origin_and_secret_bounds():
    for length in (32, 128):
        cfg = SecuritySettings.from_environment(environment(
            NM_AUTH_MODE="deployed", NM_AUTH_ORIGIN="https://[::1]:8443",
            NM_AUTH_TRUSTED_PROXIES="::1", NM_AUTH_SECRET=base64.urlsafe_b64encode(bytes(range(length))).decode().rstrip("=")))
        assert cfg.allowed_host == "[::1]:8443"
    for length in (31, 129):
        with pytest.raises(SecurityConfigError):
            SecuritySettings.from_environment(environment(NM_AUTH_SECRET=base64.urlsafe_b64encode(bytes(range(length))).decode().rstrip("=")))


@pytest.mark.parametrize("proxy_setting", [None, ""])
def test_deployed_requires_explicit_proxy_from_environment(proxy_setting):
    values = environment(NM_AUTH_MODE="deployed", NM_AUTH_ORIGIN="https://localhost:8443")
    if proxy_setting is not None:
        values["NM_AUTH_TRUSTED_PROXIES"] = proxy_setting
    with pytest.raises(SecurityConfigError, match="^invalid_security_configuration$"):
        SecuritySettings.from_environment(values)


def test_deployed_requires_proxy_on_direct_construction():
    with pytest.raises(SecurityConfigError, match="^invalid_security_configuration$"):
        SecuritySettings("deployed", "https://localhost:8443", "127.0.0.1", (), False, bytes(range(32)))


@pytest.mark.parametrize("proxies", ["127.0.0.1", "::1", ",".join(f"192.0.2.{i}" for i in range(1, 17))])
def test_deployed_accepts_one_to_sixteen_explicit_proxy_ips(proxies):
    cfg = SecuritySettings.from_environment(environment(
        NM_AUTH_MODE="deployed", NM_AUTH_ORIGIN="https://localhost:8443", NM_AUTH_TRUSTED_PROXIES=proxies))
    assert cfg.trusted_proxies == tuple(proxies.split(","))


@pytest.mark.parametrize("proxies", [
    "*", "127.0.0.0/8", "::1/128", "localhost", "127.0.0.1,127.0.0.1",
    "0:0:0:0:0:0:0:1", "127.000.0.1", "127.0.0.1,", " 127.0.0.1",
    ",".join(f"192.0.2.{i}" for i in range(1, 18)),
])
def test_deployed_proxy_restrictions_remain_enforced(proxies):
    with pytest.raises(SecurityConfigError, match="^invalid_security_configuration$"):
        SecuritySettings.from_environment(environment(
            NM_AUTH_MODE="deployed", NM_AUTH_ORIGIN="https://localhost:8443", NM_AUTH_TRUSTED_PROXIES=proxies))


def test_local_proxy_policy_remains_unchanged():
    for proxies in (None, ""):
        values = environment()
        if proxies is not None:
            values["NM_AUTH_TRUSTED_PROXIES"] = proxies
        assert SecuritySettings.from_environment(values).trusted_proxies == ()
    with pytest.raises(SecurityConfigError, match="^invalid_security_configuration$"):
        SecuritySettings.from_environment(environment(NM_AUTH_TRUSTED_PROXIES="127.0.0.1"))
