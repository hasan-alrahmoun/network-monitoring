"""Explicit T08 settings validation; no environment mutation or app integration."""

import base64
from dataclasses import dataclass, field
from ipaddress import ip_address
import re
from urllib.parse import urlsplit


class SecurityConfigError(ValueError):
    pass


def _fail():
    raise SecurityConfigError("invalid_security_configuration")


@dataclass(frozen=True)
class SecuritySettings:
    mode: str
    external_origin: str
    bind_address: str
    trusted_proxies: tuple[str, ...]
    docs_enabled: bool
    secret: bytes = field(repr=False)
    workers: int = 1

    def __post_init__(self):
        # Direct construction is validated too; not just from_environment().
        if (not isinstance(self.mode, str) or self.mode not in {"local-development", "deployed"}
                or type(self.workers) is not int or self.workers != 1
                or type(self.docs_enabled) is not bool
                or not isinstance(self.secret, bytes) or not 32 <= len(self.secret) <= 128
                or not isinstance(self.external_origin, str)
                or not 1 <= len(self.external_origin) <= 512
                or not isinstance(self.trusted_proxies, tuple)):
            _fail()
        try:
            parts = urlsplit(self.external_origin)
            address = ip_address(self.bind_address)
            if (not parts.hostname or parts.username is not None or parts.password is not None
                    or parts.path or parts.query or parts.fragment
                    or not self.external_origin.isascii()
                    or any(char.isspace() or ord(char) < 32 for char in self.external_origin)
                    or parts.port is not None and not 1 <= parts.port <= 65535):
                _fail()
            host = parts.hostname
            # Fixed ASCII DNS name or bracketed IP, no wildcard/empty labels.
            try:
                ip_address(host)
            except ValueError:
                if not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*", host):
                    _fail()
            for peer in self.trusted_proxies:
                # Individual peers only; no networks, wildcard or duplicate trust.
                if not isinstance(peer, str) or str(ip_address(peer)) != peer:
                    _fail()
            if len(set(self.trusted_proxies)) != len(self.trusted_proxies) or len(self.trusted_proxies) > 16:
                _fail()
            if self.mode == "local-development":
                if (self.bind_address != "127.0.0.1" or parts.scheme != "http"
                        or host not in {"localhost", "127.0.0.1"} or self.trusted_proxies):
                    _fail()
            elif (parts.scheme != "https" or self.docs_enabled or not address.is_loopback
                  or not self.trusted_proxies):
                # Deployed mode requires explicit TLS-terminating proxy peers.
                _fail()
            # Require canonical origins, including an explicit port only when used.
            canonical_host = f"[{host}]" if ":" in host else host
            authority = canonical_host + (f":{parts.port}" if parts.port is not None else "")
            if self.external_origin != f"{parts.scheme}://{authority}":
                _fail()
        except (ValueError, TypeError, AttributeError):
            raise SecurityConfigError("invalid_security_configuration") from None

    @property
    def secure_cookie(self):
        return self.mode == "deployed"

    @property
    def session_cookie_name(self):
        return "__Host-nm_session" if self.secure_cookie else "nm_session"

    @property
    def allowed_host(self):
        return urlsplit(self.external_origin).netloc

    @classmethod
    def from_environment(cls, environ):
        """Secret is canonical unpadded base64url for 32..128 random bytes.

        A missing secret or explicit mode fails. Values are never echoed in errors.
        Actual entropy cannot be established from configuration validation.
        """
        try:
            encoded = environ.get("NM_AUTH_SECRET", "")
            if not isinstance(encoded, str) or not 43 <= len(encoded) <= 171 or not re.fullmatch(r"[A-Za-z0-9_-]+", encoded):
                _fail()
            secret = base64.b64decode(encoded + "=" * (-len(encoded) % 4), altchars=b"-_", validate=True)
            if base64.urlsafe_b64encode(secret).decode().rstrip("=") != encoded:
                _fail()
            mode = environ.get("NM_AUTH_MODE", "")
            origin = environ.get("NM_AUTH_ORIGIN", "http://127.0.0.1:8000" if mode == "local-development" else "")
            proxy_value = environ.get("NM_AUTH_TRUSTED_PROXIES", "")
            if len(proxy_value) > 1024:
                _fail()
            proxies = tuple(proxy_value.split(",")) if proxy_value else ()
            docs = environ.get("NM_AUTH_DOCS", "false")
            if docs not in {"true", "false"} or environ.get("NM_AUTH_WORKERS", "1") != "1" or environ.get("WEB_CONCURRENCY", "1") != "1":
                _fail()
            return cls(mode, origin, environ.get("NM_AUTH_BIND", "127.0.0.1"), proxies, docs == "true", secret)
        except (ValueError, TypeError, AttributeError):
            raise SecurityConfigError("invalid_security_configuration") from None
