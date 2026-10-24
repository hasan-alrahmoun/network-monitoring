"""PB-10/UC-10 HTTP contracts, permissions and historical identity preservation."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import sqlite3
from threading import Event,current_thread
from urllib.parse import urlencode

import pytest
from sqlalchemy import event,select

from network_monitoring.infrastructure.persistence import models as m
from network_monitoring.infrastructure.persistence.database import create_sqlite_engine
from test_device_management import create
from test_http_auth import setup_http,login
from test_user_management import env,assert_no_private_response

BUSINESS=tuple(t for t in m.metadata.sorted_tables if t.name not in {'users','roles','auth_sessions'})


def business_hash(env):
    with env.rt.engine.connect() as c:
        values=[list(map(tuple,c.execute(select(t).order_by(*t.primary_key.columns)).all())) for t in BUSINESS]
    return hashlib.sha256(json.dumps(values).encode()).hexdigest()


def url(device_id=1,**query):
    return f'/devices/{device_id}/icmp-history?'+urlencode(dict(from_us=0,to_us=300)|query)


@pytest.fixture
def history_env(env):
    create(env);create(env,'127.0.0.2',name='Other device')
    with env.rt.engine.begin() as c:
        c.execute(m.icmp_checks.insert(),[
            dict(id=9,device_id=1,checked_at=100,outcome='EXECUTION_ERROR',rtt_ms=None),
            dict(id=2,device_id=1,checked_at=200,outcome='NO_RESPONSE',rtt_ms=None),
            dict(id=8,device_id=1,checked_at=200,outcome='SUCCESS',rtt_ms=12.5),
            dict(id=10,device_id=1,checked_at=300,outcome='SUCCESS',rtt_ms=0.0),
            dict(id=6,device_id=1,checked_at=0,outcome='SUCCESS',rtt_ms=1.25),
            dict(id=11,device_id=2,checked_at=150,outcome='NO_RESPONSE',rtt_ms=None)])
    return env


def test_public_contract_chronological_order_and_db_offload(history_env):
    env=history_env;before=business_hash(env)
    def worker_only(*args):assert current_thread().name.startswith('nm-auth-db')
    event.listen(env.rt.engine,'before_cursor_execute',worker_only)
    try:response=env.client.get(url())
    finally:event.remove(env.rt.engine,'before_cursor_execute',worker_only)
    assert response.status_code==200
    page=response.json()
    assert set(page)=={'device','from_us','to_us','checks','next_cursor'}
    assert page['device']==dict(id=1,name='Lab router',ipv4_address='127.0.0.1',deleted_at=None)
    assert page['from_us']==0 and page['to_us']==300 and page['next_cursor'] is None
    assert [row['id'] for row in page['checks']]==[6,9,2,8,10]
    for row in page['checks']:
        assert set(row)=={'id','device_id','checked_at','outcome','rtt_ms'} and row['device_id']==1
        if row['outcome']!='SUCCESS':assert row['rtt_ms'] is None
    assert [row['rtt_ms'] for row in page['checks']]==[1.25,None,None,12.5,0.0]
    assert business_hash(env)==before
    assert_no_private_response(env,response)


def test_viewer_has_same_read_access(history_env):
    env=history_env;expected=env.client.get(url()).json();before=business_hash(env)
    env.client.cookies.clear();assert login(env.client,'viewer').status_code==200
    response=env.client.get(url())
    assert response.status_code==200 and response.json()==expected
    assert_no_private_response(env,response)
    assert business_hash(env)==before


def test_composite_cursor_does_not_skip_tied_timestamps(history_env):
    env=history_env;before=business_hash(env)
    page=env.client.get(url(limit=3)).json()
    assert [row['id'] for row in page['checks']]==[6,9,2]
    assert page['next_cursor']==dict(after_checked_at=200,after_id=2)
    following=env.client.get(url(limit=3,**page['next_cursor'])).json()
    assert [row['id'] for row in following['checks']]==[8,10] and following['next_cursor'] is None
    seen=[];cursor={}
    while True:
        page=env.client.get(url(limit=1,**cursor)).json()
        seen.extend(row['id'] for row in page['checks'])
        if page['next_cursor'] is None:break
        cursor=page['next_cursor']
    assert seen==[6,9,2,8,10] and len(seen)==len(set(seen))
    assert business_hash(env)==before


@pytest.mark.parametrize('start,end,expected',[(0,0,[6]),(100,200,[9,2,8]),(200,200,[2,8]),
    (201,299,[]),(301,2**63-1,[])])
def test_inclusive_period_boundaries(history_env,start,end,expected):
    response=history_env.client.get(url(from_us=start,to_us=end))
    assert response.status_code==200
    assert [row['id'] for row in response.json()['checks']]==expected
    assert response.json()['next_cursor'] is None


def test_cursor_is_a_position_and_never_changes_device_scope(history_env):
    env=history_env
    assert [row['id'] for row in env.client.get(url(after_checked_at=200,after_id=3)).json()['checks']]==[8,10]
    other=env.client.get(url(2,after_checked_at=0,after_id=6)).json()
    assert [row['id'] for row in other['checks']]==[11]
    assert other['checks'][0]['device_id']==2
    assert env.client.get(url(after_checked_at=300,after_id=2**63-1)).json()['checks']==[]


def test_empty_history_is_not_a_missing_device(history_env):
    env=history_env;new=create(env,'127.0.0.3')
    response=env.client.get(url(new['id']))
    assert response.status_code==200 and response.json()['checks']==[] and response.json()['next_cursor'] is None
    missing=env.client.get(url(999))
    assert missing.status_code==404 and missing.json()=={'detail':'not_found'}
    assert_no_private_response(env,missing)


@pytest.mark.parametrize('configuration',['disabled','icmp-off','config-removed'])
def test_history_does_not_depend_on_active_configuration(history_env,configuration):
    env=history_env
    with env.rt.engine.begin() as c:
        if configuration=='disabled':c.execute(m.devices.update().where(m.devices.c.id==1).values(monitoring_enabled=False))
        elif configuration=='icmp-off':c.execute(m.configurations.update().where(m.configurations.c.device_id==1).values(icmp_enabled=False))
        else:c.execute(m.configurations.delete().where(m.configurations.c.device_id==1))
    before=business_hash(env);response=env.client.get(url())
    assert response.status_code==200 and len(response.json()['checks'])==5
    assert business_hash(env)==before


def test_soft_delete_ip_reuse_and_current_metadata_keep_stable_history(history_env):
    env=history_env
    assert env.request('PATCH','/devices/1',dict(name='Renamed historic device')).status_code==200
    assert env.request('DELETE','/devices/1',{}).status_code==200
    replacement=create(env,name='Replacement')
    with env.rt.engine.begin() as c:
        c.execute(m.icmp_checks.insert().values(id=12,device_id=replacement['id'],checked_at=100,outcome='SUCCESS',rtt_ms=5))
    before=business_hash(env);old=env.client.get(url());new=env.client.get(url(replacement['id']))
    assert old.status_code==new.status_code==200
    assert old.json()['device']['id']==1 and old.json()['device']['name']=='Renamed historic device'
    assert old.json()['device']['deleted_at'] is not None
    assert old.json()['device']['ipv4_address']==new.json()['device']['ipv4_address']
    assert [row['id'] for row in old.json()['checks']]==[6,9,2,8,10]
    assert [row['id'] for row in new.json()['checks']]==[12]
    assert business_hash(env)==before


def test_old_available_records_are_returned_without_retention_cleanup(history_env):
    env=history_env;env.clock.now+=8*86_400_000_000
    env.client.cookies.clear();assert login(env.client).status_code==200
    before=business_hash(env);response=env.client.get(url())
    assert response.status_code==200 and len(response.json()['checks'])==5
    assert business_hash(env)==before


def test_strict_query_and_identifier_contract(history_env):
    env=history_env;before=business_hash(env);root='/devices/1/icmp-history'
    for query in ['', 'from_us=0','to_us=300','from_us=301&to_us=300',
                  'from_us=-1&to_us=300','from_us=00&to_us=300','from_us=true&to_us=300',
                  'from_us=0&to_us=9223372036854775808','from_us=0&to_us=3e2',
                  'from_us=0&from_us=1&to_us=300','from_us=0&to_us=300&to_us=300',
                  'from_us=0&to_us=300&limit=0','from_us=0&to_us=300&limit=101',
                  'from_us=0&to_us=300&after_id=1','from_us=0&to_us=300&after_checked_at=100',
                  'from_us=0&to_us=300&after_checked_at=301&after_id=1',
                  'from_us=0&to_us=300&after_checked_at=100&after_id=0',
                  'from_us=0&to_us=300&after_checked_at=100&after_id=1&after_id=2',
                  'from_us=0&to_us=300&outcome=SUCCESS','from_us=0&to_us=300&device_id=2']:
        result=env.client.get(root+'?'+query)
        assert result.status_code==422
        assert_no_private_response(env,result)
    for value in ['+1',' 1','1.0','١','2026-10-24T00:00:00Z','']:
        assert env.client.get(url(from_us=value)).status_code==422
    for identifier in ['0','-1','01','true','9223372036854775808']:
        assert env.client.get(url(identifier)).status_code==422
    assert business_hash(env)==before


@pytest.mark.parametrize('change',['anonymous','revoked','disabled','expired'])
def test_invalid_session_denies_history(history_env,change):
    env=history_env
    if change=='anonymous':env.client.cookies.clear()
    else:
        with env.rt.engine.begin() as c:
            if change=='revoked':c.execute(m.auth_sessions.update().values(revoked_at_us=env.clock.now))
            elif change=='disabled':c.execute(m.users.update().where(m.users.c.id==1).values(enabled=False))
        if change=='expired':env.clock.now+=1_800_000_000
    before=business_hash(env);response=env.client.get(url())
    assert response.status_code==401 and response.json()=={'detail':'unauthenticated'}
    assert business_hash(env)==before
    assert_no_private_response(env,response)


def test_existing_transport_and_read_only_method_policies(history_env):
    env=history_env;before=business_hash(env)
    for headers in [{'Host':'other.invalid'},{'X-Forwarded-For':'192.0.2.1'}]:
        response=env.client.get(url(),headers=headers)
        assert response.status_code==400
    for method in ['POST','PUT','PATCH','DELETE']:
        assert env.request(method,url(),{}).status_code==405
    assert business_hash(env)==before


@pytest.mark.parametrize('change',['disable','revoke','idle-expiry','demote-to-reader'])
def test_transaction_rechecks_authority_after_http_grant(history_env,monkeypatch,change):
    env=history_env;entered,release=Event(),Event();repo=env.rt.icmp_history.store;original=repo.retrieve
    def delayed(*args):
        entered.set();assert release.wait(5)
        return original(*args)
    monkeypatch.setattr(repo,'retrieve',delayed)
    external=create_sqlite_engine(env.rt.engine.url.database,require_existing=True)
    before=business_hash(env)
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            try:
                pending=pool.submit(env.client.get,url());assert entered.wait(3)
                with external.connect().execution_options(sqlite_begin_immediate=True) as c:
                    with c.begin():
                        if change=='disable':c.execute(m.users.update().where(m.users.c.id==1).values(enabled=False))
                        elif change=='revoke':c.execute(m.auth_sessions.update().values(revoked_at_us=env.clock.now))
                        elif change=='demote-to-reader':c.execute(m.users.update().where(m.users.c.id==1).values(role_id=2))
                if change=='idle-expiry':env.clock.now+=1_800_000_000
            finally:release.set()
            response=pending.result(timeout=6)
        assert response.status_code==(200 if change=='demote-to-reader' else 403)
        assert_no_private_response(env,response)
        assert business_hash(env)==before
    finally:release.set();external.dispose()


@pytest.mark.parametrize('stage',['query','commit'])
def test_storage_failures_are_generic_and_leave_business_unchanged(history_env,monkeypatch,caplog,stage):
    env=history_env;before=business_hash(env);read=[False]
    execute,commit=env.rt.engine.dialect.do_execute,env.rt.engine.dialect.do_commit
    def fail(cursor,statement,parameters,context=None):
        if statement.startswith('SELECT icmp_checks.'):
            read[0]=True
            if stage=='query':raise sqlite3.OperationalError('test-only private history failure sentinel')
        return execute(cursor,statement,parameters,context)
    def fail_commit(connection):
        if read[0] and stage=='commit':raise sqlite3.OperationalError('test-only private history failure sentinel')
        return commit(connection)
    with monkeypatch.context() as patch:
        patch.setattr(env.rt.engine.dialect,'do_execute',fail)
        patch.setattr(env.rt.engine.dialect,'do_commit',fail_commit)
        response=env.client.get(url())
    assert response.status_code==503 and response.json()=={'detail':'service_unavailable'}
    assert business_hash(env)==before
    assert_no_private_response(env,response)
    assert 'private history failure sentinel' not in caplog.text
