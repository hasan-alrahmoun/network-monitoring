"""Offline Fernet vault. Never include native errors or credential data in errors."""
import hashlib
import json
import os
from pathlib import Path
import re
import stat
from dataclasses import dataclass, field

from cryptography.fernet import Fernet

from .icmp_runtime import unique_result

MAX_VAULT_BYTES = 1_048_576
REFERENCE = re.compile(r'snmp-ref:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\Z')


class VaultError(RuntimeError):
    def __init__(self):
        super().__init__('snmp_vault_unavailable')


def validated_entries(entries):
    if type(entries) is not dict or len(entries) > 4096:
        raise VaultError()
    for reference, secret in entries.items():
        if (type(reference) is not str or REFERENCE.fullmatch(reference) is None or
                type(secret) is not str or not 1 <= len(secret.encode('utf-8')) <= 255):
            raise VaultError()
    return entries


def read_bounded(path):
    with path.open('rb') as stream:
        value = stream.read(MAX_VAULT_BYTES + 1)
    if not value or len(value) > MAX_VAULT_BYTES:
        raise VaultError()
    return value


@dataclass(repr=False)
class LocalVault:
    path: Path
    fingerprint: bytes = field(repr=False)
    _entries: dict = field(repr=False)

    @classmethod
    def open(cls, path, key, repository):
        try:
            path = Path(path).resolve(strict=True)
            if path.is_relative_to(Path(repository).resolve()):
                raise VaultError()
            # Windows ACL privacy is an operator prerequisite; POSIX mode is
            # additionally enforceable without changing host permissions.
            if os.name != 'nt' and stat.S_IMODE(path.stat().st_mode) & 0o077:
                raise VaultError()
            encrypted = read_bounded(path)
            data = json.loads(Fernet(key).decrypt(encrypted), object_pairs_hook=unique_result)
            if type(data) is not dict or set(data) != {'version', 'entries'} or type(data['version']) is not int or data['version'] != 1:
                raise VaultError()
            return cls(path, hashlib.sha256(encrypted).digest(), validated_entries(data['entries']))
        except Exception:
            raise VaultError() from None

    def unchanged(self):
        try:
            return hashlib.sha256(read_bounded(self.path)).digest() == self.fingerprint
        except Exception:
            return False

    def resolve(self, reference):
        if not self.unchanged() or type(reference) is not str or REFERENCE.fullmatch(reference) is None:
            raise VaultError()
        try:
            return self._entries[reference]
        except KeyError:
            raise VaultError() from None

    def close(self):
        self._entries.clear()


def encrypted_document(key, entries):
    """Pure offline provisioning primitive; caller owns private file lifecycle."""
    try:
        payload = json.dumps({'version': 1, 'entries': validated_entries(entries)}, ensure_ascii=True).encode()
        result = Fernet(key).encrypt(payload)
        if len(result) > MAX_VAULT_BYTES:
            raise VaultError()
        return result
    except Exception:
        raise VaultError() from None
