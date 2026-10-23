"""Strict Argon2id profile, bounded parsing and unknown-account dummy work."""

import base64
import binascii
import re
import secrets

from argon2 import PasswordHasher, Type
from argon2.exceptions import HashingError, VerificationError, VerifyMismatchError

from network_monitoring.application.security import validate_password

PROFILE = dict(time_cost=3, memory_cost=65536, parallelism=1, hash_len=32, salt_len=16, type=Type.ID)
_ENCODED = re.compile(r"\$argon2id\$v=19\$m=65536,t=3,p=1\$([A-Za-z0-9+/]{22})\$([A-Za-z0-9+/]{43})", re.ASCII)


class PasswordServiceError(RuntimeError):
    """Safe failure for HTTP mapping to 503 at a later stage."""


def supported_hash(encoded: object) -> bool:
    if not isinstance(encoded, str) or len(encoded) != 97:
        return False
    match = _ENCODED.fullmatch(encoded)
    if not match:
        return False
    try:
        for component, size in zip(match.groups(), (16, 32), strict=True):
            value = base64.b64decode(component + "=" * (-len(component) % 4), validate=True)
            if len(value) != size or base64.b64encode(value).decode().rstrip("=") != component:
                return False
    except (ValueError, binascii.Error):
        return False
    return True


class Argon2Passwords:
    def __init__(self):
        self._hasher = PasswordHasher(**PROFILE)
        try:
            self._dummy = self._hasher.hash(secrets.token_urlsafe(24))
        except (HashingError, MemoryError):
            raise PasswordServiceError("password_service_unavailable") from None

    def hash(self, password: str) -> str:
        validate_password(password, new=True)
        try:
            return self._hasher.hash(password)
        except (HashingError, MemoryError):
            raise PasswordServiceError("password_service_unavailable") from None

    def verify(self, password: str, encoded: str | None, *, enabled: bool = True) -> bool:
        validate_password(password)
        eligible = enabled is True and supported_hash(encoded)
        candidate = encoded if eligible else self._dummy
        try:
            matched = self._hasher.verify(candidate, password)
        except VerifyMismatchError:
            return False
        except (VerificationError, MemoryError):
            raise PasswordServiceError("password_service_unavailable") from None
        return bool(eligible and matched)
