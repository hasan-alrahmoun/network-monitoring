"""ifAdminStatus fidelity across typed PDUs, native IPC and persisted epochs."""
import asyncio
from dataclasses import asdict, replace
import json
from pathlib import Path
import sys

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from pyasn1.type import univ
from pysnmp.proto import api, rfc1902, rfc1905
import pytest
from sqlalchemy import event, inspect, select
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError

from network_monitoring.application.snmp import COLUMNS, UPTIME, SnmpConfig, SnmpStatus, requested_oids
from network_monitoring.application.snmp_monitoring import SnmpSettings, SnmpTicket
from network_monitoring.infrastructure.snmp import _worker_result
from network_monitoring.infrastructure.snmp_worker import decode_response
from network_monitoring.infrastructure.snmp_collection_worker import collect, INDEX_ROOT, MAX_OUTPUT
from network_monitoring.infrastructure.snmp_runtime import SnmpProcesses, collection_result
from network_monitoring.infrastructure.persistence.database import create_sqlite_engine
from network_monitoring.infrastructure.persistence import models as m
from network_monitoring.infrastructure.persistence.syslog import SyslogRepository
from network_monitoring.infrastructure.syslog_runtime import SyslogSettings, SyslogRuntime
from network_monitoring.infrastructure.auth.database_work import DatabaseExecutor
from test_icmp_monitoring import db, apply as icmp_apply, snapshot
from test_snmp_monitoring import vault, REF, OWNER, SECRET, enable, success, apply as snmp_apply, current
from test_snmp import bindings
from snmp_agent_fixture import Agent

ADMIN = '1.3.6.1.2.1.2.2.1.7'
CONFIG = SnmpConfig('127.0.0.1', 'synthetic-admin-token', (2, 7))


def typed_result(value):
    response = [(oid, value if oid == ADMIN+'.2' else v) for oid, v in bindings(CONFIG)]
    return decode_response(CONFIG, None, 0, 0, response)


@pytest.mark.parametrize('value', [1, 2, 3])
def test_valid_admin_values_survive_native_and_ipc(value):
    result = typed_result(rfc1902.Integer32(value))
    assert result.status == SnmpStatus.SUCCESS
    safe = _worker_result(json.loads(json.dumps(asdict(result))), CONFIG)
    assert safe.interfaces['2']['ifAdminStatus'] == value
    assert safe.interfaces['2']['ifOperStatus'] == 1  # Independent observations.
    assert safe.interfaces['7']['ifAdminStatus'] == 1
    assert COLUMNS['ifAdminStatus'] == ADMIN


@pytest.mark.parametrize('value', [rfc1905.NoSuchObject(''), rfc1905.NoSuchInstance('')])
def test_protocol_absence_is_null_partial_success(value):
    result = typed_result(value)
    assert result.status == SnmpStatus.SUCCESS and result.interfaces['2']['ifAdminStatus'] is None
    assert result.unsupported == (ADMIN+'.2',)
    safe = _worker_result(json.loads(json.dumps(asdict(result))), CONFIG)
    assert safe.interfaces['2']['ifAdminStatus'] is None
    assert safe.interfaces['2']['ifHCInOctets'] == 2**40+2


@pytest.mark.parametrize('value', [rfc1902.Integer32(0), rfc1902.Integer32(-1),
    rfc1902.Integer32(4), rfc1902.Integer32(7), rfc1902.Counter64(1),
    rfc1902.Unsigned32(1), rfc1902.OctetString('1'), univ.Boolean(True),
    rfc1905.EndOfMibView(''), univ.Null('')])
def test_invalid_asn1_is_malformed_not_unavailable(value):
    result = typed_result(value)
    assert result.status == SnmpStatus.MALFORMED_RESPONSE
    assert not result.interfaces and result.uptime_ticks is None


@pytest.mark.parametrize('value', [0, -1, 4, True, False, 1.0, '1', {}, None])
def test_parent_rejects_forged_admin_values(value):
    result = typed_result(rfc1902.Integer32(1))
    payload = json.loads(json.dumps(asdict(result)))
    payload['interfaces']['2']['ifAdminStatus'] = value
    with pytest.raises(ValueError):
        _worker_result(payload, CONFIG)


def test_parent_rejects_old_rows_and_false_absence_claims():
    payload = json.loads(json.dumps(asdict(typed_result(rfc1902.Integer32(1)))))
    del payload['interfaces']['2']['ifAdminStatus']
    with pytest.raises(ValueError):
        _worker_result(payload, CONFIG)
    payload = json.loads(json.dumps(asdict(typed_result(rfc1905.NoSuchObject('')))))
    payload['unsupported'] = []
    with pytest.raises(ValueError):
        _worker_result(payload, CONFIG)


def agent_for(count):
    agent = Agent(SECRET)
    agent.values = {UPTIME: rfc1902.TimeTicks(10000)}
    for index in range(1, count+1):
        agent.values[f'{INDEX_ROOT}.{index}'] = rfc1902.Integer32(index)
        values = [rfc1902.OctetString(f'interface-{index}'), rfc1902.Integer32(1),
                  rfc1902.Counter64(2**64-1), rfc1902.Counter64(0),
                  rfc1905.NoSuchInstance('') if index % 4 == 0 else rfc1902.Integer32(index % 3+1)]
        for base, value in zip(COLUMNS.values(), values):
            agent.values[f'{base}.{index}'] = value
    return agent


@pytest.mark.parametrize('count,expected_sizes', [(8, [41]), (9, [41, 6]),
                                               (256, [41]*32)])
def test_real_loopback_batch_bounds_and_mixed_absence(count, expected_sizes):
    async def run():
        agent = agent_for(count)
        port = await agent.start()
        try:
            result = await collect(SnmpConfig('127.0.0.1', SECRET, port=port))
            assert result.status == SnmpStatus.SUCCESS and len(result.interfaces) == count
            protocol = api.PROTOCOL_MODULES[api.SNMP_VERSION_2C]
            gets = [oids for tag, oids in agent.requests if tag == protocol.GetRequestPDU.tagSet]
            assert [len(oids) for oids in gets] == expected_sizes
            assert len(agent.requests) == count+1+len(expected_sizes)
            assert all(tag in (protocol.GetRequestPDU.tagSet, protocol.GetNextRequestPDU.tagSet)
                       for tag, _ in agent.requests)  # No SET, no extra status round trip.
            for number, oids in enumerate(gets):
                indices = tuple(range(number*8+1, min((number+1)*8, count)+1))
                assert list(oids) == requested_oids(SnmpConfig('127.0.0.1', SECRET, indices))
            safe = collection_result(json.loads(json.dumps(asdict(result))),
                                     SnmpConfig('127.0.0.1', SECRET))
            for index in range(1, count+1):
                assert safe.interfaces[str(index)]['ifAdminStatus'] == (None if index % 4 == 0 else index % 3+1)
        finally:
            await agent.close()
    asyncio.run(run())


@pytest.mark.parametrize('mode,expected', [('too-big', SnmpStatus.AGENT_ERROR),
    ('denied', SnmpStatus.AUTH_ERROR), ('invalid-later-admin', SnmpStatus.MALFORMED_RESPONSE)])
def test_pdu_and_later_batch_errors_have_no_partial_result(db, mode, expected):
    enable(db)
    snmp_apply(db, success())
    inventory = current(db)
    with db.engine.connect() as c:
        old_metrics = c.execute(select(m.metrics)).all()
    async def run():
        agent = agent_for(9)
        if mode == 'invalid-later-admin':
            agent.values[ADMIN+'.9'] = rfc1902.Integer32(4)
        else:
            agent.mode = mode
        port = await agent.start()
        try:
            result = await collect(SnmpConfig('127.0.0.1', SECRET, port=port))
            assert result.status == expected
            assert not result.interfaces and not result.unsupported and result.uptime_ticks is None
            if mode == 'too-big':
                protocol = api.PROTOCOL_MODULES[api.SNMP_VERSION_2C]
                gets = [oids for tag, oids in agent.requests if tag == protocol.GetRequestPDU.tagSet]
                assert len(gets) == 1 and len(gets[0]) == 41
            if mode == 'invalid-later-admin':
                protocol = api.PROTOCOL_MODULES[api.SNMP_VERSION_2C]
                assert len([x for x in agent.requests if x[0] == protocol.GetRequestPDU.tagSet]) == 2
            snmp_apply(db, result)
            assert current(db) == inventory
            with db.engine.connect() as c:
                assert c.execute(select(m.metrics)).all() == old_metrics
                assert c.execute(select(m.snmp_collections.c.outcome).order_by(m.snmp_collections.c.id.desc())).first()[0] == expected.value
        finally:
            await agent.close()
    asyncio.run(run())


def test_oversized_native_response_rejected_and_worker_reaped(vault):
    async def run():
        assert MAX_OUTPUT == 1_048_576
        command_line = [sys.executable, '-c', 'import sys; sys.stdout.write("x"*(1048576+1)); sys.stdout.flush()']
        probe = SnmpProcesses(SnmpSettings(), vault.value, command=command_line)
        try:
            result = await probe.probe(SnmpTicket(1, 2130706433, 0, 1, OWNER, 1, REF))
            assert result.status == SnmpStatus.EXECUTION_ERROR and not result.interfaces
            assert not probe.processes and probe.active == 0
        finally:
            await probe.aclose()
    asyncio.run(run())


def admin_result(value, uptime):
    result = success(uptime=uptime)
    result.interfaces['2']['ifAdminStatus'] = value
    if value is None:
        result = replace(result, unsupported=result.unsupported+(ADMIN+'.2',))
    return collection_result(json.loads(json.dumps(asdict(result))), SnmpConfig('127.0.0.1', SECRET))


def test_status_changes_absence_failures_restart_and_protocol_isolation(db):
    icmp_apply(db, 'NO_RESPONSE'); icmp_apply(db, 'NO_RESPONSE')
    with db.engine.begin() as c:
        role = c.execute(m.roles.insert().values(name='Administrator')).inserted_primary_key[0]
        actor = c.execute(m.users.insert().values(username='admin-fixture', password_hash='fixture', role_id=role)).inserted_primary_key[0]
        c.execute(m.alerts.update().values(status='ACKNOWLEDGED', acknowledged_at=db.clock.now, acknowledged_by_id=actor))
        c.execute(m.syslog_messages.insert().values(received_at=db.clock.now, source_address='127.0.0.1', raw_message='retained fixture'))
    enable(db)
    before = snapshot(db)
    with db.engine.connect() as c:
        logs = c.execute(select(m.syslog_messages)).all()
    observed = [1, 2, 3, None, 2]
    identity = None
    for index, value in enumerate(observed):
        snmp_apply(db, admin_result(value, 100+index*100))
        current_id = current(db)[0]['id']
        identity = identity or current_id
        assert current_id == identity
    with db.engine.connect() as c:
        rows = c.execute(select(m.metrics).order_by(m.metrics.c.id)).mappings().all()
        assert [r['administrative_status'] for r in rows] == observed
        assert {r['interface_id'] for r in rows} == {identity}
        assert {r['operational_status'] for r in rows} == {1}
        historical = [dict(r) for r in rows]
    failure = replace(success(), status=SnmpStatus.REQUEST_TIMEOUT, uptime_ticks=None,
                      interfaces={}, unsupported=())
    snmp_apply(db, failure)
    assert current(db)[0]['id'] == identity
    with db.engine.connect() as c:
        assert [dict(r) for r in c.execute(select(m.metrics).order_by(m.metrics.c.id)).mappings()] == historical
    db.repo.recover()  # Restart changes continuity, not stored samples.
    snmp_apply(db, admin_result(None, 1000))
    assert current(db)[0]['id'] != identity
    with db.engine.connect() as c:
        all_rows = c.execute(select(m.metrics).order_by(m.metrics.c.id)).mappings().all()
        assert [dict(r) for r in all_rows[:-1]] == historical
        assert all_rows[-1]['administrative_status'] is None
        assert c.execute(select(m.syslog_messages)).all() == logs
    assert snapshot(db) == before


def test_populated_0005_migration_rollback_and_legacy_nulls(tmp_path):
    path = tmp_path/'legacy.sqlite'
    cfg = Config(str(Path(__file__).resolve().parents[1]/'alembic.ini'))
    cfg.attributes['database_path'] = path
    command.upgrade(cfg, '0005')
    engine = create_sqlite_engine(path)
    try:
        with engine.begin() as c:
            c.execute(m.devices.insert().values(id=1, name='legacy', ipv4_address=2130706433))
            c.execute(m.interfaces.insert().values(id=7, device_id=1, if_index=2))
            c.execute(m.snmp_collections.insert().values(id=11, device_id=1, collected_at=10, outcome='SUCCESS'))
            c.exec_driver_sql('INSERT INTO interface_metrics(id,device_id,collection_id,interface_id,collected_at,operational_status,in_octets,out_octets) VALUES(13,1,11,7,10,1,?,NULL)', (str(2**64-1),))
        with engine.connect() as c:
            original = c.exec_driver_sql('SELECT * FROM interface_metrics').all()
            indexes = c.exec_driver_sql("SELECT name,sql FROM sqlite_master WHERE type='index' AND tbl_name='interface_metrics' ORDER BY name").all()
        def fail_version(c, cursor, statement, params, context, many):
            if statement.startswith('UPDATE alembic_version') and "'0006'" in statement:
                raise RuntimeError('migration-fixture')
        event.listen(Engine, 'before_cursor_execute', fail_version)
        try:
            with pytest.raises(RuntimeError, match='migration-fixture'):
                command.upgrade(cfg, '0006')
        finally:
            event.remove(Engine, 'before_cursor_execute', fail_version)
        with engine.connect() as c:
            assert c.exec_driver_sql('SELECT version_num FROM alembic_version').scalar_one() == '0005'
            assert 'administrative_status' not in {x['name'] for x in inspect(c).get_columns('interface_metrics')}
            assert c.exec_driver_sql('SELECT * FROM interface_metrics').all() == original
        command.upgrade(cfg, '0006')
        with engine.connect() as c:
            row = c.execute(select(m.metrics)).mappings().one()
            assert row['id'] == 13 and row['interface_id'] == 7 and row['collection_id'] == 11
            assert row['administrative_status'] is None and row['in_octets'] == str(2**64-1)
            assert indexes == c.exec_driver_sql("SELECT name,sql FROM sqlite_master WHERE type='index' AND tbl_name='interface_metrics' ORDER BY name").all()
            diff = compare_metadata(MigrationContext.configure(c), m.metadata)
            assert len(diff) == 1 and diff[0][0] == 'add_index'
            assert diff[0][1].name == 'ix_syslog_messages_source_time'
        for value in [0, 4, -1, 1.5, 'bad']:
            with pytest.raises(IntegrityError):
                with engine.begin() as c:
                    c.exec_driver_sql('UPDATE interface_metrics SET administrative_status=? WHERE id=13', (value,))
        with engine.begin() as c:
            c.execute(m.snmp_collections.insert().values(id=12, device_id=1, collected_at=20, outcome='SUCCESS'))
            c.execute(m.metrics.insert().values(id=14, device_id=1, collection_id=12, interface_id=7,
                collected_at=20, administrative_status=3, operational_status=2))
        command.downgrade(cfg, '0005')
        with engine.connect() as c:
            assert c.exec_driver_sql('SELECT id,collection_id,interface_id FROM interface_metrics ORDER BY id').all() == [(13,11,7),(14,12,7)]
        command.upgrade(cfg, '0006')
        with engine.connect() as c:
            assert c.execute(select(m.metrics.c.administrative_status)).all() == [(None,), (None,)]
            assert c.exec_driver_sql('PRAGMA foreign_key_check').all() == []
            assert c.exec_driver_sql('PRAGMA integrity_check').scalar_one() == 'ok'
    finally:
        engine.dispose()


@pytest.mark.parametrize('revision', ['0005', '0006'])
def test_syslog_unchanged_schema_works_on_both_revisions(tmp_path, revision):
    path = tmp_path/'syslog.sqlite'
    cfg = Config(str(Path(__file__).resolve().parents[1]/'alembic.ini'))
    cfg.attributes['database_path'] = path
    command.upgrade(cfg, revision)
    engine = create_sqlite_engine(path)
    async def run():
        executor = DatabaseExecutor()
        rt = SyslogRuntime(SyslogRepository(engine), executor.run, SyslogSettings(True), test_port=0)
        try:
            await rt.start()
            assert rt.owned
        finally:
            await rt.aclose()
            await executor.aclose()
        assert not rt.owned
    try:
        asyncio.run(run())
    finally:
        engine.dispose()
