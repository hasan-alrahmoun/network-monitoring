"""T10 REST/security and real SQLite atomicity, uniqueness and history tests."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from ipaddress import IPv4Address
import hashlib
import json
import sqlite3
from threading import Event, current_thread

import pytest
from sqlalchemy import event, func, select

from network_monitoring.application.auth_ports import AuthFailure
from network_monitoring.application.devices import validated, CREATE_REQUIRED, DEVICE_FIELDS, MONITORING_FIELDS
from network_monitoring.domain.permissions import Capability, Principal
from network_monitoring.infrastructure.persistence import models as m
from network_monitoring.infrastructure.persistence.database import create_sqlite_engine
from network_monitoring.infrastructure.persistence.devices import DeviceRepository
from test_user_management import env, add_administrator, observed_queue, assert_no_private_response
from test_http_auth import setup_http, login

REFERENCE = 'snmp-ref:00000000-0000-0000-0000-000000000001'
HISTORY = (m.configurations, m.icmp_checks, m.snmp_collections, m.interfaces, m.metrics,
           m.syslog_messages, m.transitions, m.alerts)


def payload(address='127.0.0.1', **changes):
    return dict(name='Lab router', ipv4_address=address, monitoring_enabled=True,
        icmp_enabled=True, snmp_enabled=False, icmp_interval_seconds=30,
        snmp_interval_seconds=60) | changes


def create(env, address='127.0.0.1', **changes):
    result = env.request('POST', '/devices', payload(address, **changes))
    assert result.status_code == 201
    return result.json()


def actor(env):
    return env.rt.devices.actor(Principal(1, 'Administrator'), env.token, Capability.MANAGE_BUSINESS)


def fingerprint(env, tables=(m.devices,)+HISTORY):
    with env.rt.engine.connect() as c:
        rows = [list(map(tuple, c.execute(select(t).order_by(*t.primary_key.columns)).all())) for t in tables]
    return hashlib.sha256(json.dumps(rows).encode()).hexdigest()


def test_administrator_crud_configuration_and_db_offload(env):
    def worker_only(*args):
        assert current_thread().name.startswith('nm-auth-db')
    event.listen(env.rt.engine, 'before_cursor_execute', worker_only)
    try:
        device = create(env, snmp_community_reference=REFERENCE)
        assert device == dict(id=1, name='Lab router', ipv4_address='127.0.0.1',
            availability_status='UNKNOWN', monitoring_enabled=True,
            monitoring=dict(icmp_enabled=True, snmp_enabled=False, icmp_interval_seconds=30,
                snmp_interval_seconds=60, snmp_community_reference=REFERENCE))
        assert env.client.get('/devices/1').json() == device
        assert env.client.get('/devices').json() == {'devices':[device], 'next_after_id':None}
        result = env.request('PATCH','/devices/1',{'name':'Updated', 'monitoring_enabled':False, 'ipv4_address':'192.0.2.10'})
        assert result.status_code == 200 and result.json()['availability_status'] == 'UNKNOWN'
        assert result.json()['monitoring_enabled'] is False and result.json()['ipv4_address'] == '192.0.2.10'
        result = env.request('PATCH','/devices/1/monitoring',dict(icmp_enabled=False, snmp_enabled=True,
            icmp_interval_seconds=1, snmp_interval_seconds=86400, snmp_community_reference=None))
        assert result.status_code == 200
        assert result.json()['monitoring'] == dict(icmp_enabled=False,snmp_enabled=True,
            icmp_interval_seconds=1,snmp_interval_seconds=86400,snmp_community_reference=None)
        assert env.request('PATCH','/devices/1',{'monitoring_enabled':True}).json()['monitoring_enabled'] is True
        assert env.request('DELETE','/devices/1',{}).json() == {'id':1, 'deleted':True}
    finally:
        event.remove(env.rt.engine,'before_cursor_execute',worker_only)
    assert_no_private_response(env,result)
    with env.rt.engine.connect() as c:
        assert c.scalar(select(m.devices.c.ipv4_address)) == int(IPv4Address('192.0.2.10'))
        assert c.scalar(select(func.count()).select_from(m.icmp_checks)) == 0
        assert c.scalar(select(func.count()).select_from(m.alerts)) == 0


def test_viewer_reads_both_device_and_configuration(env):
    value=create(env)
    env.client.cookies.clear()
    assert login(env.client,'viewer').status_code==200
    assert env.client.get('/devices/1').json()==value
    assert env.client.get('/devices').json()['devices']==[value]


MUTATIONS = [('POST','/devices',payload()), ('PATCH','/devices/1',{'name':'Changed'}),
    ('PATCH','/devices/1/monitoring',{'icmp_enabled':False}), ('DELETE','/devices/1',{})]


@pytest.mark.parametrize('method,path,values', MUTATIONS)
@pytest.mark.parametrize('identity', ['viewer','anonymous'])
def test_mutation_permissions(env, method, path, values, identity):
    create(env)
    env.client.cookies.clear()
    proof='missing'
    if identity=='viewer':proof=login(env.client,'viewer').json()['csrf_token']
    before=fingerprint(env)
    response=env.request(method,path,values,headers={'X-CSRF-Token':proof})
    assert response.status_code==(403 if identity=='viewer' else 401)
    assert fingerprint(env)==before
    assert_no_private_response(env,response)


@pytest.mark.parametrize('path', ['/devices','/devices/1'])
def test_anonymous_reads_denied(env,path):
    env.client.cookies.clear()
    assert env.client.get(path).status_code==401


@pytest.mark.parametrize('method,path,values', MUTATIONS)
@pytest.mark.parametrize('violation', ['csrf','origin','host'])
def test_transport_failures_precede_mutation(env,method,path,values,violation):
    create(env,'192.0.2.1')
    before=fingerprint(env)
    bad={'csrf':{'X-CSRF-Token':'wrong'},'origin':{'Origin':'http://other.invalid'},'host':{'Host':'other.invalid'}}[violation]
    assert env.request(method,path,values,headers=bad).status_code==(400 if violation=='host' else 403)
    assert fingerprint(env)==before


@pytest.mark.parametrize('address', ['0.0.0.0','127.0.0.1','192.0.2.255','224.0.0.1','255.255.255.255'])
def test_canonical_ipv4_categories_and_integer_storage(env,address):
    result=create(env,address)
    assert result['ipv4_address']==address
    with env.rt.engine.connect() as c:
        assert c.scalar(select(m.devices.c.ipv4_address))==int(IPv4Address(address))
        assert c.exec_driver_sql('SELECT typeof(ipv4_address) FROM devices').scalar_one()=='integer'


@pytest.mark.parametrize('address', ['::1','1.2.3','127.000.0.1','127.0.0.1 ',' 127.0.0.1',
    '127.0.0.1\n','256.1.2.3','0x7f000001',2130706433,True,None,{},''])
def test_invalid_ipv4_rejected_without_data_change(env,address):
    before=fingerprint(env)
    assert env.request('POST','/devices',payload(address)).status_code==422
    assert fingerprint(env)==before


@pytest.mark.parametrize('name', ['', 'x'*129, ' leading', 'trailing ', '\n', 'a\x00b', 'a\u200db', '\ud800', 1, None])
def test_name_policy(env,name):
    # Escaped lone surrogates must reach the server rather than being rejected
    # by the HTTP client's UTF-8 encoder before the request is sent.
    result=env.client.post('/devices',content=json.dumps(payload(name=name)).encode('ascii'),
        headers={'Origin':env.rt.settings.external_origin,'X-CSRF-Token':env.proof,'Content-Type':'application/json'})
    assert result.status_code==422


def test_name_boundaries_unicode_and_no_normalization(env):
    assert create(env,name='x'*128)['name']=='x'*128
    assert create(env,'127.0.0.2',name='موجّه المختبر')['name']=='موجّه المختبر'


@pytest.mark.parametrize('key', sorted(CREATE_REQUIRED))
def test_creation_requires_all_explicit_fields(env,key):
    values=payload();del values[key]
    assert env.request('POST','/devices',values).status_code==422


@pytest.mark.parametrize('key', ['monitoring_enabled','icmp_enabled','snmp_enabled'])
@pytest.mark.parametrize('value', [0,1,'true',None])
def test_strict_boolean_types(env,key,value):
    assert env.request('POST','/devices',payload(**{key:value})).status_code==422


@pytest.mark.parametrize('key', ['icmp_interval_seconds','snmp_interval_seconds'])
@pytest.mark.parametrize('value', [0,-1,86401,True,1.0,'60',None])
def test_interval_validation_on_create_and_patch(env,key,value):
    create(env)
    assert env.request('POST','/devices',payload('127.0.0.2',**{key:value})).status_code==422
    before=fingerprint(env)
    assert env.request('PATCH','/devices/1/monitoring',{key:value}).status_code==422
    assert fingerprint(env)==before


@pytest.mark.parametrize('value', ['public','snmp-ref:public','env:COMMUNITY',REFERENCE.upper(),1,False,''])
def test_only_opaque_community_references_are_accepted(env,value):
    assert env.request('POST','/devices',payload(snmp_community_reference=value)).status_code==422


@pytest.mark.parametrize('path,values', [('/devices/1',{'id':2}),('/devices/1',{'availability_status':'UP'}),
    ('/devices/1',{'deleted_at':0}),('/devices/1',{'history':[]}),('/devices/1',{'role':'Administrator'}),
    ('/devices/1/monitoring',{'device_id':2}),('/devices/1/monitoring',{'snmp_community':'test-only-invalid'}),
    ('/devices/1/monitoring',{'monitoring_enabled':False})])
def test_forbidden_update_fields(env,path,values):
    create(env)
    before=fingerprint(env)
    assert env.request('PATCH',path,values).status_code==422
    assert fingerprint(env)==before


def test_server_owned_fields_and_strict_json_transport(env):
    before=fingerprint(env)
    for key,value in [('id',1),('availability_status','UP'),('deleted_at',1),('history',[]),('role','Administrator')]:
        assert env.request('POST','/devices',payload()|{key:value}).status_code==422
    headers={'Origin':env.rt.settings.external_origin,'X-CSRF-Token':env.proof,'Content-Type':'application/json'}
    for raw in [b'{',b'[]',b'null',b'{"name":"a","name":"b"}',b'{"name":NaN}',b'\xff']:
        assert env.client.post('/devices',content=raw,headers=headers).status_code==422
    assert env.client.post('/devices',content=b'x'*4097,headers=headers).status_code==413
    assert env.client.post('/devices',content=b'{}',headers=headers|{'Content-Type':'text/plain'}).status_code==415
    assert env.client.post('/devices',content=b'{}',headers=list(headers.items())+[('Content-Type','application/json')]).status_code==415
    assert fingerprint(env)==before


def test_pagination_whitelists_noops_and_duplicate_ip(env):
    first=create(env,'192.0.2.1');second=create(env,'192.0.2.2')
    assert env.client.get('/devices?limit=1').json()=={'devices':[first],'next_after_id':1}
    assert env.client.get('/devices?limit=1&after_id=1').json()=={'devices':[second],'next_after_id':None}
    assert set(first)=={'id','name','ipv4_address','availability_status','monitoring_enabled','monitoring'}
    assert set(first['monitoring'])==set(MONITORING_FIELDS)
    before=fingerprint(env)
    for path in ['/devices/1','/devices/1/monitoring']:
        assert env.request('PATCH',path,{}).json()==first
    assert env.request('PATCH','/devices/1',{'ipv4_address':'192.0.2.1'}).json()==first
    assert env.request('POST','/devices',payload('192.0.2.1')).status_code==409
    assert env.request('PATCH','/devices/2',{'ipv4_address':'192.0.2.1'}).status_code==409
    assert fingerprint(env)==before


@pytest.mark.parametrize('query', ['limit=0','limit=101','limit=-1','limit=true','limit=01',
    'after_id=-1','after_id=9223372036854775808','limit=1&limit=2','unknown=1'])
def test_strict_pagination_bounds(env,query):
    assert env.client.get('/devices?'+query).status_code==422


def seed_history(env,target_id):
    with env.rt.engine.begin() as c:
        c.execute(m.icmp_checks.insert().values(device_id=target_id,checked_at=10,outcome='NO_RESPONSE'))
        c.execute(m.snmp_collections.insert().values(id=1,device_id=target_id,collected_at=10,outcome='SUCCESS'))
        c.execute(m.interfaces.insert().values(id=1,device_id=target_id,if_index=1))
        c.execute(m.metrics.insert().values(device_id=target_id,collection_id=1,interface_id=1,collected_at=10,in_octets='42'))
        c.execute(m.syslog_messages.insert().values(device_id=target_id,received_at=10,source_address='127.0.0.1',raw_message='test-only history'))
        c.execute(m.transitions.insert().values(id=1,device_id=target_id,occurred_at=10,previous_status='UP',new_status='DOWN'))
        c.execute(m.alerts.insert().values(device_id=target_id,transition_id=1,created_at=10))


def test_soft_delete_preserves_all_relationships_and_reuses_ip(env):
    device=create(env)
    seed_history(env,device['id'])
    before=fingerprint(env,HISTORY)
    result=env.request('DELETE','/devices/1',{})
    assert result.status_code==200 and result.json()=={'id':1,'deleted':True}
    with env.rt.engine.connect() as c:
        deleted=c.scalar(select(m.devices.c.deleted_at).where(m.devices.c.id==1))
        assert deleted==env.clock.now
        assert c.scalar(select(m.devices.c.monitoring_enabled).where(m.devices.c.id==1)) is False
    env.clock.now+=1
    assert env.request('DELETE','/devices/1',{}).json()==result.json()
    with env.rt.engine.connect() as c:
        assert c.scalar(select(m.devices.c.deleted_at).where(m.devices.c.id==1))==deleted
    assert fingerprint(env,HISTORY)==before
    assert env.client.get('/devices').json()=={'devices':[],'next_after_id':None}
    assert env.client.get('/devices/1').status_code==404
    for path in ['/devices/1','/devices/1/monitoring']:
        assert env.request('PATCH',path,{}).status_code==404
    replacement=create(env)
    assert replacement['id']!=device['id']
    with env.rt.engine.connect() as c:
        for table in HISTORY:
            assert c.scalar(select(func.count()).select_from(table).where(table.c.device_id==1))==1
        assert c.scalar(select(func.count()).select_from(m.devices))==2


def test_configuration_changes_never_generate_or_mutate_history(env):
    create(env);seed_history(env,1)
    before=fingerprint(env,HISTORY[1:])
    with env.rt.engine.begin() as c:
        c.execute(m.devices.update().where(m.devices.c.id==1).values(availability_status='UP'))
    result=env.request('PATCH','/devices/1/monitoring',{'icmp_enabled':False,'snmp_enabled':True})
    assert result.status_code==200 and result.json()['availability_status']=='UP'
    assert fingerprint(env,HISTORY[1:])==before


@pytest.mark.parametrize('path,method', [('/devices/999','GET'),('/devices/999','PATCH'),
    ('/devices/999/monitoring','PATCH'),('/devices/999','DELETE')])
def test_missing_devices(env,path,method):
    response=env.client.get(path) if method=='GET' else env.request(method,path,{})
    assert response.status_code==404 and response.json()=={'detail':'not_found'}


@pytest.mark.parametrize('operation', ['create','update','monitoring','delete'])
@pytest.mark.parametrize('failure', ['statement','commit'])
def test_statement_and_commit_failures_roll_back(env,monkeypatch,operation,failure):
    if operation!='create':create(env)
    before=fingerprint(env)
    execute=env.rt.engine.dialect.do_execute;commit=env.rt.engine.dialect.do_commit
    dirty=[False]
    def execute_or_fail(cursor,statement,parameters,context=None):
        if statement.startswith(('INSERT INTO devices ','UPDATE devices ','INSERT INTO monitoring_configurations ','UPDATE monitoring_configurations ')):
            dirty[0]=True
            if failure=='statement' and (operation!='create' or statement.startswith('INSERT INTO monitoring_configurations ')):
                raise sqlite3.OperationalError('test-only device storage failure')
        return execute(cursor,statement,parameters,context)
    def commit_or_fail(connection):
        if dirty[0] and failure=='commit':raise sqlite3.OperationalError('test-only device commit failure')
        return commit(connection)
    monkeypatch.setattr(env.rt.engine.dialect,'do_execute',execute_or_fail)
    monkeypatch.setattr(env.rt.engine.dialect,'do_commit',commit_or_fail)
    choices={'create':('POST','/devices',payload()),'update':('PATCH','/devices/1',{'name':'Changed'}),
        'monitoring':('PATCH','/devices/1/monitoring',{'icmp_interval_seconds':10}),'delete':('DELETE','/devices/1',{})}
    method,path,values=choices[operation]
    result=env.request(method,path,values)
    assert result.status_code==503 and result.json()=={'detail':'service_unavailable'}
    assert_no_private_response(env,result)
    assert fingerprint(env)==before
    assert env.rt.engine._writer_admission.snapshot()['owner']==0


@pytest.mark.parametrize('change', ['demote','disable','revoke','expiry','clock_rollback'])
@pytest.mark.parametrize('operation', ['create','update','monitoring','delete'])
def test_requester_changes_during_writer_wait_deny_mutation(env,change,operation):
    create(env);add_administrator(env)
    service=env.rt.devices;requester=actor(env)
    gate=env.rt.engine._writer_admission;held=gate.acquire();queued=observed_queue(gate)
    external=create_sqlite_engine(env.rt.engine.url.database,require_existing=True)
    values=validated(payload('127.0.0.2'),CREATE_REQUIRED,DEVICE_FIELDS|MONITORING_FIELDS)
    values['snmp_community_reference']=None
    repo=service.store
    operations={'create':lambda:repo.create(requester,env.rt.auth._now,values),
        'update':lambda:repo.update(requester,env.rt.auth._now,1,{'name':'Changed'}),
        'monitoring':lambda:repo.update_monitoring(requester,env.rt.auth._now,1,{'icmp_enabled':False}),
        'delete':lambda:repo.delete(requester,env.rt.auth._now,1)}
    before=fingerprint(env)
    with ThreadPoolExecutor(max_workers=1) as pool:
        try:
            pending=pool.submit(operations[operation])
            assert queued.wait(3)
            with external.connect().execution_options(sqlite_begin_immediate=True) as c:
                with c.begin():
                    if change=='demote':c.execute(m.users.update().where(m.users.c.id==1).values(role_id=2))
                    elif change=='disable':c.execute(m.users.update().where(m.users.c.id==1).values(enabled=False))
                    elif change=='revoke':c.execute(m.auth_sessions.update().where(m.auth_sessions.c.token_digest==requester.session_digest).values(revoked_at_us=env.clock.now))
            if change=='expiry':env.clock.now+=1_800_000_000
            elif change=='clock_rollback':env.clock.now-=1
        finally:
            gate.release(held);external.dispose()
        with pytest.raises(AuthFailure,match='^access_denied$'):pending.result(timeout=6)
    assert fingerprint(env)==before


@pytest.mark.parametrize('operation', ['create','update'])
def test_independent_sqlite_writers_cannot_duplicate_active_ip(env,operation):
    if operation=='update':create(env,'192.0.2.1');create(env,'192.0.2.2')
    requester=actor(env);path=env.rt.engine.url.database
    engines=[create_sqlite_engine(path,require_existing=True) for _ in range(3)]
    ready=[Event(),Event()]
    for index,engine in enumerate(engines[:2]):
        def entering(c,cursor,statement,parameters,context,many,signal=ready[index]):
            if statement=='BEGIN IMMEDIATE':signal.set()
        event.listen(engine,'before_cursor_execute',entering)
    values=validated(payload('192.0.2.99'),CREATE_REQUIRED,DEVICE_FIELDS|MONITORING_FIELDS)
    values['snmp_community_reference']=None
    def mutate(index):
        repo=DeviceRepository(engines[index])
        try:
            if operation=='create':repo.create(requester,env.rt.auth._now,values)
            else:repo.update(requester,env.rt.auth._now,index+1,{'ipv4_address':int(IPv4Address('192.0.2.99'))})
            return 'ok'
        except AuthFailure as error:return error.code
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            with engines[2].connect().execution_options(sqlite_begin_immediate=True) as held:
                with held.begin():
                    jobs=[pool.submit(mutate,i) for i in range(2)]
                    assert all(signal.wait(3) for signal in ready)
            assert sorted(job.result(timeout=6) for job in jobs)==['device_conflict','ok']
        with env.rt.engine.connect() as c:
            assert c.scalar(select(func.count()).select_from(m.devices).where(m.devices.c.deleted_at.is_(None),
                m.devices.c.ipv4_address==int(IPv4Address('192.0.2.99'))))==1
            assert c.scalar(select(func.count()).select_from(m.configurations))==(1 if operation=='create' else 2)
    finally:
        for engine in engines:engine.dispose()


def test_unsafe_legacy_reference_is_not_exposed(env):
    create(env)
    with env.rt.engine.begin() as c:
        c.execute(m.configurations.update().values(snmp_community_reference='test-only invalid legacy value'))
    response=env.client.get('/devices/1')
    assert response.status_code==503 and response.json()=={'detail':'service_unavailable'}
