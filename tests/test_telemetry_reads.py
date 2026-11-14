"""PB-14 real HTTP/SQLite contract, identity, bytes and authorization tests."""
import base64
import json
import asyncio
import time
from threading import Event
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from urllib.parse import urlencode

import pytest
from sqlalchemy import event, select

from network_monitoring.application.auth_ports import AuthFailure
from network_monitoring.application.telemetry_reads import ReadQuery
from network_monitoring.application.telemetry_reads import TelemetryReads
from network_monitoring.infrastructure.auth.database_work import DatabaseExecutor
from network_monitoring.infrastructure.persistence import models as m
from network_monitoring.infrastructure.persistence.database import create_sqlite_engine
from network_monitoring.infrastructure.persistence.snmp_reads import SnmpReadRepository
from network_monitoring.infrastructure.persistence.telemetry_reads import text_value
from network_monitoring.infrastructure.persistence.syslog import SyslogRepository
from network_monitoring.infrastructure.syslog import parse_datagram
from network_monitoring.infrastructure.syslog_runtime import ReceivedEvent
from network_monitoring.presentation.telemetry_reads import response
from network_monitoring.presentation.security import HTTPAuthError
from test_http_auth import setup_http, login
from test_user_management import env, assert_no_private_response
from test_device_management import create


ROOT = '/devices/1/snmp'
PATHS = [ROOT, ROOT+'/interfaces', ROOT+'/interfaces/1',
         ROOT+'/interfaces/1/history?from_us=0&to_us=300',
         ROOT+'/collections?from_us=0&to_us=300', '/syslog-events?from_us=0&to_us=300', '/syslog-events/1']


@pytest.fixture
def telemetry(env):
    create(env); create(env, '127.0.0.2')
    with env.rt.engine.begin() as c:
        c.execute(m.snmp_collections.insert(), [dict(id=i, device_id=1, collected_at=t,
            outcome=outcome, uptime_ticks=None) for i,t,outcome in
            [(1,100,'SUCCESS'), (2,200,'SUCCESS'), (3,200,'REQUEST_TIMEOUT'), (4,300,'EXECUTION_ERROR')]])
        c.execute(m.interfaces.insert(), [dict(id=1,device_id=1,if_index=1,description='old',retired_at=250),
            dict(id=2,device_id=1,if_index=1,description='new',retired_at=None),
            dict(id=3,device_id=1,if_index=2,description=None,retired_at=None)])
        c.execute(m.metrics.insert(), [dict(id=i,device_id=1,interface_id=iface,collection_id=col,
            collected_at=t,administrative_status=status,operational_status=7,
            in_octets='18446744073709551615',out_octets='0') for i,iface,col,t,status in
            [(1,1,1,100,1),(2,1,2,200,None),(3,2,2,200,3)]])
        c.execute(m.syslog_messages.insert(), [dict(id=i,device_id=d,received_at=t,
            source_address='127.0.0.1',raw_message='legacy\x00<script>',message=None,
            hostname=None,parse_status=status,severity=sev,facility=0,raw_bytes=raw)
            for i,d,t,status,sev,raw in [(1,1,100,'SUCCESS',0,b'\xff\x00'),
                (2,None,200,'FAILED',None,b'failed'),(3,1,200,'UNKNOWN',None,None)]])
    return env


@pytest.mark.parametrize('path', PATHS)
def test_roles_anonymous_and_no_store(telemetry, path):
    e=telemetry
    admin=e.client.get(path); assert admin.status_code==200, admin.text
    assert_no_private_response(e, admin)
    e.client.cookies.clear(); assert login(e.client,'viewer').status_code==200
    assert e.client.get(path).json()==admin.json()
    e.client.cookies.clear(); assert e.client.get(path).status_code==401


def test_snmp_summary_inventory_and_retired_identity(telemetry):
    c=telemetry.client
    summary=c.get(ROOT).json()
    assert summary['latest_collection']['id']==4
    assert summary['last_successful_collection']['id']==2
    assert summary['last_attempt_age_us']==telemetry.clock.now-300
    assert 'administrative_status_supported' not in summary
    page=c.get(ROOT+'/interfaces?limit=1').json()
    assert page['interfaces'][0]['id']==2
    assert page['interfaces'][0]['latest_sample']['administrative_status']==3
    assert page['next_cursor']=={'after_if_index':1}
    next_page=c.get(ROOT+'/interfaces?limit=1&'+urlencode(page['next_cursor'])).json()
    assert next_page['interfaces'][0]['id']==3 and next_page['interfaces'][0]['latest_sample'] is None
    old=c.get(ROOT+'/interfaces/1').json()['interface']
    assert old['retired_at']==250 and old['latest_sample']['id']==2
    assert old['latest_sample']['administrative_status'] is None
    assert old['latest_sample']['in_octets']=='18446744073709551615'
    assert old['latest_sample']['out_octets']=='0'
    assert c.get('/devices/2/snmp/interfaces/1').status_code==404
    assert c.get('/devices/999/snmp').status_code==404


@pytest.mark.parametrize('delta,skew,age',[(-1,False,1),(0,False,0),(1,True,None)])
def test_clock_older_equal_future(telemetry,delta,skew,age):
    e=telemetry
    with e.rt.engine.begin() as c:
        c.execute(m.snmp_collections.update().where(m.snmp_collections.c.id==4)
            .values(collected_at=e.clock.now+delta))
    page=e.client.get(ROOT).json()
    assert page['clock_skew'] is skew and page['last_attempt_age_us']==age
    assert page['last_success_age_us']==e.clock.now-200


def test_applied_time_independently_flags_skew_and_empty_history(env):
    create(env)
    with env.rt.engine.begin() as c:
        c.execute(m.snmp_monitoring_state.update().values(last_applied_at=env.clock.now+1))
    page=env.client.get(ROOT).json()
    assert page['clock_skew'] and page['last_attempt_age_us'] is None and page['last_success_age_us'] is None
    assert env.client.get(ROOT+'/interfaces').json()['interfaces']==[]


@pytest.mark.parametrize('delta,skew,age',[(-1,False,1),(0,False,0),(1,True,None)])
def test_last_success_and_apply_clock_boundaries(telemetry,delta,skew,age):
    e=telemetry
    with e.rt.engine.begin() as c:
        c.execute(m.snmp_collections.update().where(m.snmp_collections.c.id==2).values(collected_at=e.clock.now+delta))
        c.execute(m.snmp_monitoring_state.update().where(m.snmp_monitoring_state.c.device_id==1)
            .values(last_applied_at=e.clock.now+delta))
    result=e.client.get(ROOT).json()
    assert result['clock_skew'] is skew
    assert result['last_success_age_us']==age and result['last_attempt_age_us']==age


@pytest.mark.parametrize('text,cap,expected',[('aé',2,'a'),('a😀',4,'a'),('é',2,'é'),('\x00x',1,'\x00')])
def test_utf8_boundary_never_expands_or_replaces(text,cap,expected):
    value,truncated=text_value(text.encode()[:cap+1],cap)
    assert value==expected and len(value.encode())<=cap
    assert truncated is (len(text.encode())>cap)


def test_composite_keysets_inclusive_boundaries_and_deleted_history(telemetry):
    e=telemetry
    first=e.client.get(ROOT+'/collections?from_us=200&to_us=200&limit=1').json()
    assert first['collections'][0]['id']==2
    assert first['next_cursor']==dict(after_collected_at=200,after_id=2)
    next_page=e.client.get(ROOT+'/collections?from_us=200&to_us=200&limit=1&'+urlencode(first['next_cursor'])).json()
    assert [r['id'] for r in next_page['collections']]==[3] and next_page['next_cursor'] is None
    hist=e.client.get(ROOT+'/interfaces/1/history?from_us=100&to_us=200&limit=1').json()
    assert hist['next_cursor']==dict(after_collected_at=100,after_id=1)
    assert e.request('DELETE','/devices/1',{}).status_code==200
    assert e.client.get(ROOT).status_code==200
    assert e.client.get(ROOT+'/interfaces/1/history?from_us=0&to_us=300').status_code==200


def test_syslog_filters_association_bytes_and_no_blob_list_fetch(telemetry):
    e=telemetry; statements=[]
    def observe(c,cu,sql,*args): statements.append(sql)
    event.listen(e.rt.engine,'before_cursor_execute',observe)
    try: page=e.client.get('/syslog-events?from_us=0&to_us=300&limit=1').json()
    finally: event.remove(e.rt.engine,'before_cursor_execute',observe)
    assert page['events'][0]['id']==3
    assert page['next_cursor']==dict(before_received_at=200,before_id=3)
    assert any('raw_bytes IS NOT NULL' in sql for sql in statements)
    assert not any('substr(syslog_messages.raw_bytes' in sql for sql in statements)
    following=e.client.get('/syslog-events?from_us=0&to_us=300&'+urlencode(page['next_cursor'])).json()
    assert [r['id'] for r in following['events']]==[2,1]
    for filters,expected in [('association=unlinked',[2]),('device_id=1',[3,1]),
        ('severity=0',[1]),('severity=unknown',[3,2]),('parse_status=FAILED',[2]),('device_id=999',[])]:
        result=e.client.get('/syslog-events?from_us=0&to_us=300&'+filters)
        assert result.status_code==200 and [r['id'] for r in result.json()['events']]==expected
    detail=e.client.get('/syslog-events/1').json()
    assert base64.b64decode(detail['raw_bytes_base64'])==b'\xff\x00' and detail['pri']==0
    assert e.client.get('/syslog-events/3').json()['raw_bytes_base64'] is None
    assert e.client.get('/syslog-events/999').status_code==404


def test_operational_write_max_bytes_and_legacy_projection(telemetry):
    e=telemetry; raw=bytes(range(256))*8
    SyslogRepository(e.rt.engine).insert_batch([ReceivedEvent(parse_datagram(raw,('127.0.0.1',123)),250,0)])
    with e.rt.engine.begin() as c:
        c.execute(m.syslog_messages.update().where(m.syslog_messages.c.id==3).values(
            raw_message='\x01'*20000,message='é'*10000,hostname='\x01'*2000))
    detail=e.client.get('/syslog-events/4')
    assert base64.b64decode(detail.json()['raw_bytes_base64'])==raw
    assert len(detail.content)<=131072
    legacy=e.client.get('/syslog-events/3').json()
    assert legacy['raw_message_truncated'] and legacy['message_truncated'] and legacy['hostname_truncated']
    assert len(legacy['raw_message'].encode())==8192 and len(legacy['message'].encode())==8192
    assert legacy['raw_bytes_base64'] is None
    page=e.client.get('/syslog-events?from_us=200&to_us=200').json()
    item=page['events'][0]
    assert len(item['raw_message_preview'].encode())==256 and len(item['hostname'].encode())==128


@pytest.mark.parametrize('path',[
    ROOT+'?x=1', ROOT+'/interfaces?limit=101', ROOT+'/interfaces?after_if_index=2147483648',
    ROOT+'/collections?from_us=0&to_us=604800000001', ROOT+'/collections?from_us=0',
    ROOT+'/collections?from_us=0&to_us=300&after_id=1',
    '/syslog-events?from_us=0&to_us=86400000001', '/syslog-events?from_us=00&to_us=1',
    '/syslog-events?from_us=0&to_us=1&severity=8', '/syslog-events?from_us=0&to_us=1&source_address=127.00.0.1',
    '/syslog-events?from_us=0&to_us=1&device_id=1&association=unlinked',
    '/syslog-events?from_us=0&to_us=1&limit=1&limit=2', '/syslog-events/1?limit=1'])
def test_invalid_queries(telemetry,path):
    result=telemetry.client.get(path)
    assert result.status_code==422 and result.json()=={'detail':'invalid_request'}


def test_exact_int64_cursor_round_trip(telemetry):
    e=telemetry; high=2**63-2
    with e.rt.engine.begin() as c:
        c.execute(m.syslog_messages.insert(),[dict(id=high+i,received_at=high,source_address='127.0.0.1',raw_message='x') for i in (0,1)])
    root=f'/syslog-events?from_us={high}&to_us={high}&limit=1'
    first=e.client.get(root)
    assert str(2**63-1) in first.text
    cursor=json.loads(first.content,parse_int=int)['next_cursor']
    assert cursor==dict(before_received_at=high,before_id=2**63-1)
    second=e.client.get(root+'&'+urlencode(cursor)).json()
    assert second['events'][0]['id']==high and second['next_cursor'] is None


@pytest.mark.parametrize('path,key',[(ROOT+'/collections','collections'),
    (ROOT+'/interfaces/1/history','samples')])
def test_snmp_exact_int64_cursor_round_trip(telemetry,path,key):
    e=telemetry; high=2**63-2
    with e.rt.engine.begin() as c:
        c.execute(m.snmp_collections.insert(),[dict(id=high+i,device_id=1,
            collected_at=high,outcome='SUCCESS') for i in (0,1)])
        c.execute(m.metrics.insert(),[dict(id=high+i,device_id=1,interface_id=1,
            collection_id=high+i,collected_at=high,administrative_status=i+1) for i in (0,1)])
    root=path+f'?from_us={high}&to_us={high}&limit=1'
    first=e.client.get(root)
    assert first.status_code==200
    cursor=json.loads(first.content,parse_int=int)['next_cursor']
    assert cursor==dict(after_collected_at=high,after_id=high)
    second=e.client.get(root+'&'+urlencode(cursor)).json()
    assert second[key][0]['id']==high+1 and second['next_cursor'] is None


@pytest.mark.parametrize('state',['revoked','disabled','role'])
def test_transaction_rechecks_authority(telemetry,state):
    e=telemetry
    with e.rt.engine.begin() as c:
        if state=='revoked': c.execute(m.auth_sessions.update().values(revoked_at_us=e.clock.now))
        elif state=='disabled': c.execute(m.users.update().where(m.users.c.id==1).values(enabled=False))
        else: c.execute(m.users.update().where(m.users.c.id==1).values(role_id=2))
    repo=e.rt.telemetry_reads.snmp
    if state=='role': assert repo.retrieve(e.actor,e.clock,'summary',1,None,None,ReadQuery())['device']['id']==1
    else:
        with pytest.raises(AuthFailure,match='access_denied'):
            repo.retrieve(e.actor,e.clock,'summary',1,None,None,ReadQuery())


@pytest.mark.parametrize('elapsed',[1800000001,43200000000])
def test_transaction_rechecks_idle_and_absolute_expiry(telemetry,elapsed):
    e=telemetry; e.clock.now+=elapsed
    with pytest.raises(AuthFailure,match='access_denied'):
        e.rt.telemetry_reads.snmp.retrieve(e.actor,e.clock,'summary',1,None,None,ReadQuery())


def test_real_serialized_caps_and_no_partial_success():
    with pytest.raises(HTTPAuthError) as error: response({'text':'\x01'*22000})
    assert error.value.status==503
    with pytest.raises(HTTPAuthError): response({'text':'x'*1048576},True)


def test_native_cancellation_retains_four_slots_and_drains():
    entered=[Event() for _ in range(4)]; release=Event()
    class Store:
        def retrieve(self, actor, clock, kind, device_id, interface_id, event_id, query):
            entered[device_id-1].set()
            assert release.wait(5)
            return device_id
    async def scenario():
        executor=DatabaseExecutor()
        service=TelemetryReads(SimpleNamespace(_db_work=executor.run,_now=lambda:0),Store(),Store())
        tasks=[asyncio.create_task(service.retrieve(None,'summary',device_id=i+1)) for i in range(4)]
        try:
            for signal in entered: assert await asyncio.to_thread(signal.wait,3)
            tasks[0].cancel()
            with pytest.raises(asyncio.CancelledError): await tasks[0]
            assert service.active==4 and executor._active==4
            with pytest.raises(AuthFailure,match='storage_unavailable'):
                await service.retrieve(None,'summary',device_id=5)
            release.set()
            assert await asyncio.gather(*tasks[1:])==[2,3,4]
            await executor.aclose()
            await asyncio.sleep(0)
            assert service.active==0 and not service.pending
        finally:
            release.set()
            await asyncio.gather(*tasks,return_exceptions=True)
            await executor.aclose()
    asyncio.run(scenario())


def test_cancel_before_submission_and_failed_submission_release():
    async def scenario():
        executor=DatabaseExecutor()
        store=SimpleNamespace(retrieve=lambda *args: {})
        service=TelemetryReads(SimpleNamespace(_db_work=executor.run,_now=lambda:0),store,store)
        await executor.aclose()
        for _ in range(6):
            with pytest.raises(AuthFailure): await service.retrieve(None,'summary',device_id=1)
            assert service.active==0
        task=asyncio.create_task(service.retrieve(None,'summary',device_id=1))
        task.cancel()
        with pytest.raises(asyncio.CancelledError): await task
        assert service.active==0
    asyncio.run(scenario())


def test_shared_executor_saturation_releases_read_slot():
    async def scenario():
        executor=DatabaseExecutor(); executor.CAPACITY=1
        entered=Event(); release=Event()
        def hold(): entered.set(); assert release.wait(5)
        task=asyncio.create_task(executor.run(hold))
        try:
            assert await asyncio.to_thread(entered.wait,3)
            store=SimpleNamespace(retrieve=lambda *args: {})
            service=TelemetryReads(SimpleNamespace(_db_work=executor.run,_now=lambda:0),store,store)
            with pytest.raises(AuthFailure): await service.retrieve(None,'summary',device_id=1)
            assert service.active==0 and executor._active==1
        finally:
            release.set(); await task; await executor.aclose()
    asyncio.run(scenario())


def test_progress_budget_rollback_cleanup_and_recovery(telemetry):
    repo=telemetry.rt.telemetry_reads.snmp
    with pytest.raises(AuthFailure,match='storage_unavailable'):
        with repo.snapshot(telemetry.actor,telemetry.clock,{'0006','0007'}) as (c,now):
            c.exec_driver_sql('WITH RECURSIVE x(n) AS (VALUES(1) UNION ALL SELECT n+1 FROM x WHERE n<10000000) SELECT sum(n) FROM x').scalar()
    assert telemetry.client.get(ROOT).status_code==200
    with telemetry.rt.engine.connect() as c:
        assert not c.in_transaction()
        assert c.exec_driver_sql('PRAGMA integrity_check').scalar()=='ok'


def test_wait_counts_against_wall_budget_and_restores_hook(telemetry):
    repo=telemetry.rt.telemetry_reads.snmp
    repo.MAX_SECONDS=.01
    with pytest.raises(AuthFailure,match='storage_unavailable'):
        with repo.snapshot(telemetry.actor,telemetry.clock,{'0006','0007'}): time.sleep(.02)
    repo.MAX_SECONDS=.250
    assert telemetry.client.get(ROOT).status_code==200


@pytest.mark.parametrize('revision',['0002','0003','0004','0005','0006','0007'])
def test_revision_gates_after_authorization(telemetry,revision):
    e=telemetry
    with e.rt.engine.begin() as c: c.exec_driver_sql('UPDATE alembic_version SET version_num=?',(revision,))
    assert e.client.get(ROOT).status_code==(200 if revision in {'0006','0007'} else 503)
    assert e.client.get('/syslog-events?from_us=0&to_us=300').status_code==(200 if revision in {'0005','0006','0007'} else 503)
    assert e.client.get('/devices').status_code==200


def test_all_list_maxima_with_actual_json_and_sql_projection(telemetry):
    e=telemetry; control='\x01'
    with e.rt.engine.begin() as c:
        c.execute(m.devices.update().where(m.devices.c.id==1).values(name=control*10000))
        c.execute(m.interfaces.insert(),[dict(id=100+i,device_id=1,if_index=100+i,
            description=control*10000) for i in range(101)])
        c.execute(m.snmp_collections.insert(),[dict(id=100+i,device_id=1,collected_at=1000+i,
            outcome='SUCCESS',uptime_ticks=4294967295) for i in range(101)])
        c.execute(m.metrics.insert(),[dict(id=100+i,device_id=1,interface_id=100+i,collection_id=200,
            collected_at=1100,administrative_status=3,operational_status=7,
            in_octets='18446744073709551615',out_octets='18446744073709551615') for i in range(101)])
        c.execute(m.metrics.insert(),[dict(id=300+i,device_id=1,interface_id=1,collection_id=100+i,
            collected_at=1000+i,in_octets='18446744073709551615',out_octets='18446744073709551615') for i in range(101)])
        c.execute(m.interfaces.update().where(m.interfaces.c.id==1).values(description=control*10000))
        c.execute(m.syslog_messages.insert(),[dict(id=100+i,device_id=1,received_at=1000+i,
            raw_message=control*20000,message=control*20000,hostname=control*10000,
            source_address=control*10000,raw_bytes=b'x'*2048) for i in range(101)])
    for path,key,ceiling in [(ROOT+'/interfaces','interfaces',663633),
        (ROOT+'/interfaces/1/history?from_us=1000&to_us=1100','samples',38816),
        (ROOT+'/collections?from_us=1000&to_us=1100','collections',18503),
        ('/syslog-events?from_us=1000&to_us=1100&limit=100','events',781792)]:
        result=e.client.get(path)
        assert result.status_code==200,result.text
        assert len(result.json()[key])==100 and result.json()['next_cursor'] is not None
        assert len(result.content)<=ceiling<1048576
    detail=e.client.get('/syslog-events/100')
    assert detail.status_code==200 and len(detail.content)<=108122<131072
    assert base64.b64decode(detail.json()['raw_bytes_base64'])==b'x'*2048


def test_read_transaction_contains_authorization_no_writes_and_closes_before_json(telemetry,monkeypatch):
    e=telemetry; statements=[]
    def observe(c,cu,sql,*args): statements.append(sql)
    event.listen(e.rt.engine,'before_cursor_execute',observe)
    try:
        result=e.rt.telemetry_reads.snmp.retrieve(e.actor,e.clock,'interfaces',1,None,None,ReadQuery())
    finally: event.remove(e.rt.engine,'before_cursor_execute',observe)
    assert statements[0]=='BEGIN'
    assert any('auth_sessions' in sql for sql in statements)
    assert not any(sql.startswith(('UPDATE','INSERT','DELETE','BEGIN IMMEDIATE')) for sql in statements)
    assert response(result,True).status_code==200


def test_query_paths_use_existing_indexes_and_row_limits(telemetry):
    e=telemetry; statements=[]
    def observe(c,cu,sql,params,*args):
        if sql.startswith('SELECT') and ('interface_metrics' in sql or 'syslog_messages' in sql):
            statements.append((sql,params))
    event.listen(e.rt.engine,'before_cursor_execute',observe)
    try:
        e.client.get(ROOT+'/interfaces/1/history?from_us=0&to_us=300&limit=1')
        e.client.get('/syslog-events?from_us=0&to_us=300&limit=1')
    finally: event.remove(e.rt.engine,'before_cursor_execute',observe)
    with e.rt.engine.connect() as c:
        plans=[c.exec_driver_sql('EXPLAIN QUERY PLAN '+sql,params).all() for sql,params in statements]
    joined=str(plans)
    assert 'ix_interface_metrics_interface_time' in joined and 'ix_syslog_messages_received_at' in joined
    assert all('LIMIT' in sql and 2 in params for sql,params in statements)


def test_snapshot_is_pinned_before_clock_against_concurrent_session_touch(telemetry):
    e=telemetry; updated=Event()
    writer=create_sqlite_engine(e.rt.engine.url.database,require_existing=True)
    def touch():
        with writer.begin() as c:
            c.execute(m.auth_sessions.update().values(last_seen_at_us=e.clock.now+1))
            updated.set()
    with ThreadPoolExecutor(max_workers=1) as pool:
        future=None
        def clock():
            nonlocal future
            future=pool.submit(touch)
            assert updated.wait(2)
            time.sleep(.02)  # Let a writer commit if no read snapshot is pinned.
            return e.clock.now
        try:
            result=e.rt.telemetry_reads.snmp.retrieve(e.actor,clock,'summary',1,None,None,ReadQuery())
            assert result['device']['id']==1
            future.result(timeout=3)
        finally: writer.dispose()
