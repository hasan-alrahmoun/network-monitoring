"""Offline vault editor: stop monitoring; supply key/community through private prompts."""
import argparse
from getpass import getpass
import os
import sys
from pathlib import Path
import tempfile

from network_monitoring.infrastructure.icmp_runtime import SchedulerLease
from network_monitoring.infrastructure.snmp_vault import LocalVault, VaultError, REFERENCE, encrypted_document


def provision(database, path, key, reference, community, *, revoke=False):
    """Require the monitoring lease, so no live worker can use a rotated secret."""
    path = Path(path).resolve()
    repository = Path(__file__).resolve().parents[1]
    database = Path(database).resolve(strict=True)
    if not database.is_file() or path.is_relative_to(repository) or not path.parent.is_dir():
        raise VaultError()
    if type(reference) is not str or REFERENCE.fullmatch(reference) is None:
        raise VaultError()
    lease = SchedulerLease(database)
    lease.acquire()
    temporary = None
    vault = None
    try:
        entries = {}
        if path.exists():
            vault = LocalVault.open(path, key, repository)
            entries.update(vault._entries)
        if revoke:
            entries.pop(reference, None)
        else:
            entries[reference] = community
        encrypted = encrypted_document(key, entries)
        # The directory must already have private Windows ACLs. mkstemp uses
        # mode 0600 on POSIX; no global permission or trust changes occur.
        handle, name = tempfile.mkstemp(prefix='.snmp-vault-', dir=path.parent)
        temporary = Path(name)
        with os.fdopen(handle, 'wb') as stream:
            stream.write(encrypted)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        temporary = None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
        if vault is not None:
            vault.close()
        lease.release()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database', required=True)
    parser.add_argument('--vault', required=True)
    parser.add_argument('--reference', required=True)
    parser.add_argument('--revoke', action='store_true')
    args = parser.parse_args()
    key = community = None
    try:
        if not sys.stdin.isatty():
            raise VaultError()
        key = getpass('Separately provisioned Fernet key: ').encode('ascii')
        community = None if args.revoke else getpass('Read-only community: ')
        provision(args.database, args.vault, key, args.reference, community, revoke=args.revoke)
    except Exception:
        print('snmp_vault_provisioning_failed')
        return 1
    finally:
        key = community = None
    print('snmp_vault_updated_offline')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
