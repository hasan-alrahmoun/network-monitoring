"""PB-11 contracts on migrated SQLite, private vaults and native workers."""
import asyncio
from dataclasses import asdict, replace
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace

from cryptography.fernet import Fernet
import pytest
from sqlalchemy import select, update, event

from network_monitoring.application.snmp import SnmpConfig, SnmpResult, SnmpStatus
from network_monitoring.application.snmp_monitoring import SnmpSettings, SnmpTicket
from network_monitoring.infrastructure.snmp_vault import LocalVault, VaultError, encrypted_document
from network_monitoring.infrastructure.snmp_runtime import SnmpProcesses, collection_result, MonitoringGroup, SharedLeaseMember
from network_monitoring.infrastructure.persistence.snmp_monitoring import SnmpRepository
from network_monitoring.infrastructure.persistence import models as m
from network_monitoring.infrastructure.icmp_runtime import SchedulerLease, worker_python
from network_monitoring.application.icmp_scheduler import IcmpScheduler
from network_monitoring.infrastructure.auth.database_work import DatabaseExecutor
from test_icmp_monitoring import db, OWNER, snapshot

REF = 'snmp-ref:12345678-1234-1234-1234-123456789abc'
SECRET = 'synthetic-test-community-\"\\é'


def test_additive_snmp_revision_keeps_offline_auth_maintenance_compatible(db):
    from network_monitoring.infrastructure.auth.maintenance import open_maintenance_engine
    engine = open_maintenance_engine(db.path.resolve())
    try:
        with engine.connect() as conn:
            assert conn.exec_driver_sql('SELECT version_num FROM alembic_version').scalar_one() == '0006'
    finally:
        engine.dispose()


@pytest.fixture
def vault(tmp_path):
    directory = tempfile.TemporaryDirectory(prefix='nm-pb11-vault-')
    tmp_path = Path(directory.name)
    key = Fernet.generate_key()
    path = tmp_path / 'private.vault'
    path.write_bytes(encrypted_document(key, {REF: SECRET}))
    path.chmod(0o600)
    value = LocalVault.open(path, key, tmp_path / 'repository')
    try:
        yield SimpleNamespace(value=value, path=path, key=key)
    finally:
        value.close()
        directory.cleanup()


def enable(db):
    with db.engine.begin() as conn:
        conn.execute(update(m.configurations).values(icmp_enabled=False, snmp_enabled=True,
            snmp_community_reference=REF, snmp_interval_seconds=1))
    db.repo = SnmpRepository(db.engine)


def success(indices=(2,), uptime=100, descriptions=None):
    descriptions = descriptions or {i: f'interface-{i}' for i in indices}
    return SnmpResult(SnmpStatus.SUCCESS, uptime, {str(i): {'ifDescr': descriptions[i],
        'ifOperStatus': 1, 'ifHCInOctets': 2**64-1, 'ifHCOutOctets': None,
        'ifAdminStatus': 1} for i in indices},
        tuple(f'1.3.6.1.2.1.31.1.1.1.10.{i}' for i in indices))


def apply(db, value):
    ticket = db.repo.claim(OWNER, 1, db.clock)[0]
    assert db.repo.complete(ticket, value, db.clock)
    db.clock.now += 1_000_001
    return ticket


def current(db):
    with db.engine.connect() as conn:
        return conn.execute(select(m.interfaces).where(m.interfaces.c.retired_at.is_(None))
            .order_by(m.interfaces.c.if_index)).mappings().all()


def test_vault_authenticated_no_secret_repr_and_changed_file_fences(vault):
    assert vault.value.resolve(REF) == SECRET
    assert SECRET not in repr(vault.value)
    wrong = Fernet.generate_key()
    with pytest.raises(VaultError, match='^snmp_vault_unavailable$'):
        LocalVault.open(vault.path, wrong, vault.path.parent / 'repo')
    vault.path.write_bytes(encrypted_document(vault.key, {REF: 'rotated-test-only'}))
    assert not vault.value.unchanged()
    with pytest.raises(VaultError):
        vault.value.resolve(REF)


@pytest.mark.parametrize('value', [None, '', 'public', REF.upper(), REF+' ', 'snmp-ref:../key'])
def test_invalid_or_missing_reference_fails_closed(vault, value):
    with pytest.raises(VaultError):
        vault.value.resolve(value)


@pytest.mark.parametrize('entries', [{REF: ''}, {REF: 'x'*256}, {'public': 'community'}, [], {REF: 12}])
def test_vault_rejects_invalid_entries(entries):
    with pytest.raises(VaultError):
        encrypted_document(Fernet.generate_key(), entries)


def test_vault_rejects_repository_path_and_tampering(vault):
    with pytest.raises(VaultError):
        LocalVault.open(vault.path, vault.key, vault.path.parent)
    encrypted = bytearray(vault.path.read_bytes()); encrypted[-10] ^= 1
    vault.path.write_bytes(encrypted)
    with pytest.raises(VaultError):
        LocalVault.open(vault.path, vault.key, vault.path.parent/'repo')


def test_collection_persists_exact_counter_null_and_independent_icmp(db):
    enable(db)
    before = snapshot(db)
    ticket = apply(db, success())
    assert snapshot(db) == before
    assert not db.repo.complete(ticket, success(), db.clock)
    with db.engine.connect() as conn:
        row = conn.execute(select(m.metrics)).mappings().one()
        assert row['in_octets'] == '18446744073709551615'
        assert row['out_octets'] is None
        assert conn.exec_driver_sql('SELECT typeof(in_octets) FROM interface_metrics').scalar_one() == 'text'


@pytest.mark.parametrize('status', list(SnmpStatus)[1:])
def test_failure_preserves_interfaces_icmp_and_breaks_continuity(db, status):
    enable(db); apply(db, success())
    first = current(db)[0]['id']; before = snapshot(db)
    apply(db, SnmpResult(status))
    assert current(db)[0]['id'] == first
    assert snapshot(db) == before
    apply(db, success(uptime=300))
    assert current(db)[0]['id'] != first


def test_continuity_reuses_identity_but_reindex_does_not(db):
    enable(db); apply(db, success())
    first = current(db)[0]['id']
    apply(db, success(uptime=200))
    assert current(db)[0]['id'] == first
    apply(db, success((7,), uptime=300, descriptions={7: 'interface-2'}))
    assert current(db)[0]['id'] != first


@pytest.mark.parametrize('result', [success(uptime=0), success(uptime=None),
    success(descriptions={2: ''}), success(descriptions={2: 'replacement'}),
    success((2, 3), descriptions={2: 'same', 3: 'same'})])
def test_ambiguous_inventory_starts_new_identity(db, result):
    enable(db); apply(db, success())
    first = current(db)[0]['id']; apply(db, result)
    assert all(row['id'] != first for row in current(db))


def test_complete_empty_inventory_retires_but_errors_never_do(db):
    enable(db); apply(db, success())
    apply(db, SnmpResult(SnmpStatus.REQUEST_TIMEOUT))
    assert current(db)
    apply(db, success((), uptime=300))
    assert not current(db)


@pytest.mark.parametrize('sql', [
    'UPDATE devices SET monitoring_enabled=0',
    'UPDATE devices SET deleted_at=1',
    'UPDATE devices SET ipv4_address=2130706434',
    'UPDATE monitoring_configurations SET snmp_enabled=0',
    'UPDATE monitoring_configurations SET snmp_interval_seconds=2',
    "UPDATE monitoring_configurations SET snmp_community_reference=NULL",
])
def test_config_changes_fence_pending_results(db, sql):
    enable(db)
    ticket = db.repo.claim(OWNER, 1, db.clock)[0]
    with db.engine.begin() as conn:
        conn.exec_driver_sql(sql)
    assert not db.repo.complete(ticket, success(), db.clock)
    assert not current(db)


def test_aba_and_scheduler_recovery_fence_old_owner(db):
    enable(db); ticket = db.repo.claim(OWNER, 1, db.clock)[0]
    with db.engine.begin() as conn:
        conn.execute(update(m.configurations).values(snmp_enabled=False))
        conn.execute(update(m.configurations).values(snmp_enabled=True))
    assert not db.repo.complete(ticket, success(), db.clock)
    db.repo.recover(); ticket = db.repo.claim(OWNER, 1, db.clock)[0]
    db.repo.recover()
    assert not db.repo.complete(ticket, success(), db.clock)


def test_vault_rotation_rejects_result_without_history(db, vault):
    enable(db); db.repo = SnmpRepository(db.engine, vault.value)
    ticket = db.repo.claim(OWNER, 1, db.clock)[0]
    vault.path.write_bytes(encrypted_document(vault.key, {}))
    assert not db.repo.complete(ticket, success(), db.clock)
    assert not current(db)


@pytest.mark.parametrize('stage', ['INSERT INTO snmp_collections', 'INSERT INTO network_interfaces',
    'INSERT INTO interface_metrics', 'UPDATE snmp_monitoring_state', 'commit'])
def test_collection_inventory_metrics_rollback_together(db, stage):
    enable(db); ticket = db.repo.claim(OWNER, 1, db.clock)[0]
    def failure(*args):
        if stage == 'commit' or args[2].startswith(stage):
            raise RuntimeError('synthetic failure')
    target = 'commit' if stage == 'commit' else 'before_cursor_execute'
    event.listen(db.engine, target, failure)
    try:
        with pytest.raises(RuntimeError):
            db.repo.complete(ticket, success(), db.clock)
    finally:
        event.remove(db.engine, target, failure)
    assert not current(db)
    with db.engine.connect() as conn:
        assert conn.execute(select(m.snmp_collections)).all() == []
        assert conn.execute(select(m.metrics)).all() == []


def test_worker_parser_validates_and_redacts():
    data = json.loads(json.dumps(asdict(success(descriptions={2: SECRET}))))
    result = collection_result(data, SnmpConfig('127.0.0.1', SECRET))
    assert result.interfaces['2']['ifDescr'] == '[REDACTED]'
    data['interfaces']['02'] = data['interfaces'].pop('2')
    with pytest.raises(ValueError):
        collection_result(data, SnmpConfig('127.0.0.1', SECRET))


@pytest.mark.parametrize('field,value', [('concurrency', 6), ('concurrency', True),
    ('total_timeout', float('inf')), ('total_timeout', 0), ('enabled', 1)])
def test_settings_are_bounded(field, value):
    with pytest.raises(ValueError):
        SnmpSettings(**{field: value})


def test_real_stalled_child_terminated_and_reaped(vault):
    async def run():
        probe = SnmpProcesses(SnmpSettings(total_timeout=1), vault.value,
            command=[worker_python(), '-c', 'import time; time.sleep(60)'])
        result = await probe.probe(SnmpTicket(1, 2130706433, 0, 1, OWNER, 1, REF))
        assert result.status == SnmpStatus.EXECUTION_ERROR
        await probe.aclose()
        assert not probe.processes and probe.active == 0
    asyncio.run(run())


def test_missing_credential_never_spawns_worker(vault, monkeypatch):
    async def forbidden(*args, **kwargs):
        raise AssertionError('must not spawn')
    monkeypatch.setattr(asyncio, 'create_subprocess_exec', forbidden)
    async def run():
        probe = SnmpProcesses(SnmpSettings(), vault.value)
        result = await probe.probe(SnmpTicket(1, 2130706433, 0, 1, OWNER, 1, None))
        assert result.status == SnmpStatus.EXECUTION_ERROR
        assert probe.active == 0
    asyncio.run(run())


def test_five_collections_no_overlap_and_group_releases_after_drain(db, vault):
    enable(db)
    with db.engine.begin() as conn:
        for index in range(2, 9):
            conn.execute(m.devices.insert().values(id=index, name=f'lab-{index}', ipv4_address=index))
            conn.execute(m.configurations.insert().values(device_id=index, icmp_enabled=False,
                snmp_enabled=True, snmp_community_reference=REF, icmp_interval_seconds=1, snmp_interval_seconds=1))
    class Gated:
        def __init__(self):
            self.release = asyncio.Event(); self.started = set(); self.closed = False
        async def probe(self, ticket):
            assert ticket.device_id not in self.started
            self.started.add(ticket.device_id)
            await self.release.wait()
            return success()
        async def aclose(self):
            self.closed = True; self.release.set()
    async def run():
        executor = DatabaseExecutor(); probe = Gated()
        scheduler = IcmpScheduler(db.repo, executor.run, probe, SharedLeaseMember(), SnmpSettings(), db.clock)
        group = MonitoringGroup(SchedulerLease(db.path), [scheduler])
        try:
            await group.start()
            for _ in range(100):
                if len(probe.started) == 5:
                    break
                await asyncio.sleep(.01)
            assert len(probe.started) == len(scheduler.tasks) == 5
            await scheduler.run_once()
            assert len(probe.started) == 5
            with pytest.raises(Exception, match='monitoring_owner_unavailable'):
                SchedulerLease(db.path).acquire()
        finally:
            await group.aclose(); await executor.aclose()
        assert probe.closed and not scheduler.tasks and not group.owned
        lease = SchedulerLease(db.path); lease.acquire(); lease.release()
        with db.engine.connect() as conn:
            assert conn.execute(select(m.snmp_monitoring_state.c.claim_owner).where(
                m.snmp_monitoring_state.c.claim_owner.is_not(None))).all() == []
    asyncio.run(run())


@pytest.mark.parametrize('output', ['not json', '{"status":"SUCCESS"}', 'x'*1_048_577], ids=['non-json', 'missing-fields', 'oversized'])
def test_invalid_or_oversized_native_output_is_safe(vault, output, tmp_path):
    script = tmp_path/'worker.py'
    script.write_text('import sys\nsys.stdin.buffer.read()\nsys.stdout.write('+repr(output)+')\n')
    async def run():
        probe = SnmpProcesses(SnmpSettings(), vault.value, command=[worker_python(), str(script)])
        try:
            result = await probe.probe(SnmpTicket(1, 2130706433, 0, 1, OWNER, 1, REF))
            assert result == SnmpResult(SnmpStatus.EXECUTION_ERROR)
        finally:
            await probe.aclose()
        assert not probe.processes and probe.active == 0
    asyncio.run(run())


def test_native_cancellation_reaps_worker(vault):
    async def run():
        probe = SnmpProcesses(SnmpSettings(), vault.value,
            command=[worker_python(), '-c', 'import sys,time;sys.stdin.buffer.read();time.sleep(60)'])
        task = asyncio.create_task(probe.probe(SnmpTicket(1, 2130706433, 0, 1, OWNER, 1, REF)))
        try:
            for _ in range(100):
                if probe.processes:
                    break
                await asyncio.sleep(.01)
            assert probe.processes
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        finally:
            await probe.aclose()
        assert not probe.processes and probe.active == 0
    asyncio.run(run())


def test_offline_provisioning_rotation_revocation_and_live_owner_conflict(db, vault):
    import importlib.util
    script = Path(__file__).resolve().parents[1]/'scripts/provision_snmp_vault.py'
    spec = importlib.util.spec_from_file_location('pb11_provisioning', script)
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    lease = SchedulerLease(db.path); lease.acquire()
    try:
        with pytest.raises(Exception, match='monitoring_owner_unavailable'):
            module.provision(db.path, vault.path, vault.key, REF, 'new-synthetic-secret')
    finally:
        lease.release()
    module.provision(db.path, vault.path, vault.key, REF, 'new-synthetic-secret')
    updated = LocalVault.open(vault.path, vault.key, vault.path.parent/'repo')
    assert updated.resolve(REF) == 'new-synthetic-secret'; updated.close()
    module.provision(db.path, vault.path, vault.key, REF, None, revoke=True)
    updated = LocalVault.open(vault.path, vault.key, vault.path.parent/'repo')
    with pytest.raises(VaultError):
        updated.resolve(REF)
    updated.close()
