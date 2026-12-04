"""PB-13 regression contracts against disposable DELETE-only migrated databases."""
from sqlalchemy import update
import pytest
from network_monitoring.application.auth_ports import AuthFailure
from network_monitoring.infrastructure.persistence import models as m
from network_monitoring.infrastructure.persistence.workspace import WorkspaceRepository
from test_http_auth import setup_http, login
from test_user_management import env, assert_no_private_response
from test_device_management import create


def test_shell_asset_and_role_boundaries(env):
    for path in ['/','/monitoring','/syslog','/administration','/workspace-assets/workspace.js','/workspace-assets/workspace.css']:
        response=env.client.get(path)
        assert response.status_code==200
        assert_no_private_response(env,response)
    assert "script-src 'self'" in env.client.get('/monitoring').headers['content-security-policy']
    env.client.cookies.clear();assert login(env.client,'viewer').status_code==200
    assert env.client.get('/monitoring').status_code==200
    syslog = env.client.get('/syslog?device_id=42')
    assert syslog.status_code == 200
    assert syslog.headers['cache-control'] == 'no-store'
    assert "script-src 'self'" in syslog.headers['content-security-policy']
    assert 'id="syslog-view"' in syslog.text
    assert env.client.get('/administration').status_code==403
    assert env.client.get('/monitoring-snapshot').status_code==200
    assert env.client.get('/workspace-assets/not-a-file').status_code==404
    env.client.cookies.clear()
    for path in ['/monitoring','/syslog','/administration','/workspace-assets/workspace.js','/monitoring-snapshot']:
        assert env.client.get(path).status_code==401


def test_truthful_null_status_freshness_and_totals(env):
    create(env);create(env,'127.0.0.2',name='Other');create(env,'127.0.0.3',name='Disabled')
    with env.rt.engine.begin() as c:
        c.execute(update(m.devices).where(m.devices.c.id==1).values(availability_status='UP'))
        c.execute(update(m.devices).where(m.devices.c.id==2).values(availability_status='DOWN'))
        c.execute(update(m.devices).where(m.devices.c.id==3).values(monitoring_enabled=False))
        c.execute(m.icmp_checks.insert(),[
            dict(device_id=1,checked_at=100,outcome='SUCCESS',rtt_ms=3.5),
            dict(device_id=1,checked_at=200,outcome='EXECUTION_ERROR',rtt_ms=None),
            dict(device_id=2,checked_at=200,outcome='NO_RESPONSE',rtt_ms=None)])
    data=env.client.get('/monitoring-snapshot').json()
    assert data['total_registered']==3 and data['distribution']==dict(UP=1,DOWN=1,UNKNOWN=1)
    one,two,three=data['devices']
    assert one['availability_status']=='UP' and one['last_outcome']=='EXECUTION_ERROR'
    assert one['last_attempt_us']==200 and one['last_success_us']==100 and one['rtt_ms'] is None
    assert two['last_success_us'] is None and two['availability_status']=='DOWN'
    assert three['freshness']=='disabled' and three['last_attempt_us'] is None
    assert data['latest_successful_rtt_mean_ms'] is None and data['latest_successful_rtt_count']==0
    env.clock.now+=120_000_000
    data=env.client.get('/monitoring-snapshot').json()
    assert data['devices'][0]['freshness']=='stale'
    assert data['devices'][0]['availability_status']=='UP'
    assert data['snapshot_us']==env.clock.now


def test_filter_keyset_and_deleted_exclusion(env):
    create(env,name='Literal % router');create(env,'127.0.0.2',name='Other');create(env,'127.0.0.3')
    assert env.request('DELETE','/devices/3',{}).status_code==200
    first=env.client.get('/monitoring-snapshot?limit=1').json()
    assert first['total_registered']==2 and first['next_after_id']==1
    second=env.client.get('/monitoring-snapshot?limit=1&after_id=1').json()
    assert second['devices'][0]['id']==2 and second['next_after_id'] is None
    assert env.client.get('/monitoring-snapshot?q=%25').json()['filtered_count']==1
    assert env.client.get('/monitoring-snapshot?q=127.0.0.2').json()['devices'][0]['id']==2
    assert env.client.get('/monitoring-snapshot?q=UNKNOWN').json()['filtered_count']==2
    assert env.client.get('/monitoring-snapshot?device_id=3').status_code==404
    assert env.client.get('/monitoring/devices/3').status_code==404
    assert env.client.get('/monitoring/devices/1').status_code==200


@pytest.mark.parametrize('query',['limit=101','limit=0','after_id=-1','q=a&q=b','extra=1','device_id=0','q='+('x'*121)])
def test_bounded_query(env,query):
    assert env.client.get('/monitoring-snapshot?'+query).status_code==422


def test_projection_revalidates_session_in_transaction(env):
    with env.rt.engine.begin() as c:
        c.execute(update(m.users).where(m.users.c.id==1).values(enabled=False))
    with pytest.raises(AuthFailure):
        WorkspaceRepository(env.rt.engine).retrieve(env.actor,env.rt.auth._now)


def test_empty_snapshot(env):
    response=env.client.get('/monitoring-snapshot');assert response.status_code==200
    data=response.json()
    assert data['devices']==[] and data['total_registered']==0
    assert data['alerts']==dict(OPEN=0,ACKNOWLEDGED=0,RESOLVED=0)
    assert_no_private_response(env,response)


def test_alert_lifecycle_counts_and_deleted_device_metadata(env):
    from test_alert_management import outage, probe
    outage(env)
    response=env.client.get('/monitoring-snapshot').json()
    assert response['alerts']==dict(OPEN=1,ACKNOWLEDGED=0,RESOLVED=0)
    assert response['unresolved_alerts'][0]['deleted_at'] is None
    assert env.request('POST','/alerts/1/acknowledge',{}).status_code==200
    response=env.client.get('/monitoring-snapshot').json()
    assert response['alerts']==dict(OPEN=0,ACKNOWLEDGED=1,RESOLVED=0)
    assert response['distribution']['DOWN']==1
    probe(env,'SUCCESS')
    response=env.client.get('/monitoring-snapshot').json()
    assert response['alerts']==dict(OPEN=0,ACKNOWLEDGED=0,RESOLVED=1)
    assert response['unresolved_alerts']==[]
    probe(env,'NO_RESPONSE');probe(env,'NO_RESPONSE')
    assert env.request('DELETE','/devices/1',{}).status_code==200
    response=env.client.get('/monitoring-snapshot').json()
    assert response['total_registered']==0
    assert response['unresolved_alerts'][0]['deleted_at'] is not None


def test_latest_success_denominator_and_check_tie_order(env):
    create(env);create(env,'127.0.0.2')
    with env.rt.engine.begin() as c:
        c.execute(m.icmp_checks.insert(),[
            dict(device_id=1,checked_at=100,outcome='NO_RESPONSE',rtt_ms=None),
            dict(device_id=1,checked_at=100,outcome='SUCCESS',rtt_ms=0.0),
            dict(device_id=2,checked_at=200,outcome='SUCCESS',rtt_ms=2.0)])
    data=env.client.get('/monitoring-snapshot').json()
    assert data['latest_successful_rtt_count']==2
    assert data['latest_successful_rtt_mean_ms']==1.0
    assert data['devices'][0]['rtt_ms']==0.0
    assert data['devices'][0]['last_outcome']=='SUCCESS'


def test_snapshot_database_work_offloaded_and_alert_pagination(env):
    from threading import current_thread
    from sqlalchemy import event
    from test_alert_management import outage
    outage(env);outage(env,'127.0.0.2')
    def worker(*args):assert current_thread().name.startswith('nm-auth-db')
    event.listen(env.rt.engine,'before_cursor_execute',worker)
    try:
        first=env.client.get('/monitoring-snapshot?limit=1').json()
        second=env.client.get('/monitoring-snapshot?limit=1&alert_after_id=1').json()
    finally:event.remove(env.rt.engine,'before_cursor_execute',worker)
    assert first['next_alert_after_id']==1
    assert second['unresolved_alerts'][0]['id']==2 and second['next_alert_after_id'] is None

def test_device_rtt_scope_and_index_plan(env):
    from sqlalchemy import event
    create(env);create(env,'127.0.0.2')
    with env.rt.engine.begin() as c:
        c.execute(m.icmp_checks.insert(),[
            dict(device_id=1,checked_at=100,outcome='SUCCESS',rtt_ms=2.0),
            dict(device_id=2,checked_at=100,outcome='SUCCESS',rtt_ms=98.0)])
    plans=[]
    def inspect(conn,cursor,statement,parameters,context,many):
        if statement.startswith('SELECT avg('):
            plans.extend(conn.exec_driver_sql('EXPLAIN QUERY PLAN '+statement,parameters).all())
    event.listen(env.rt.engine,'before_cursor_execute',inspect)
    try:
        data=env.client.get('/monitoring-snapshot?device_id=1').json()
    finally:
        event.remove(env.rt.engine,'before_cursor_execute',inspect)
    assert data['rtt_scope']=='device'
    assert data['latest_successful_rtt_mean_ms']==2.0
    assert data['latest_successful_rtt_count']==1
    assert data['total_registered']==2
    detail='\n'.join(str(row) for row in plans)
    assert 'SEARCH devices USING INTEGER PRIMARY KEY' in detail
    assert 'ix_icmp_checks_device_time' in detail
    assert 'SCAN devices' not in detail
    fleet=env.client.get('/monitoring-snapshot').json()
    assert fleet['rtt_scope']=='fleet' and fleet['latest_successful_rtt_mean_ms']==50.0
