"""PB-09 HTTP security, public contracts and T11 lifecycle compatibility."""
import asyncio
import json
import sqlite3
from threading import current_thread

import pytest
from sqlalchemy import event, func, select

from network_monitoring.application.icmp import ProbeResult, ProbeStatus
from network_monitoring.application.icmp_scheduler import IcmpScheduler
from network_monitoring.application.monitoring import MonitoringSettings
from network_monitoring.infrastructure.icmp_runtime import SchedulerLease
from network_monitoring.infrastructure.persistence import models as m
from network_monitoring.infrastructure.persistence.monitoring import MonitoringRepository
from test_http_auth import setup_http, login
from test_user_management import env, assert_no_private_response
from test_device_management import create, fingerprint

PUBLIC = {'id','device_id','transition_id','created_at','status','acknowledged_at',
          'acknowledged_by_id','resolved_at','device'}


def probe(env, outcome, device_id=1):
    repo=MonitoringRepository(env.rt.engine)
    jobs=repo.claim('a'*32,20,env.rt.auth._now)
    selected=[t for t in jobs if t.device_id==device_id]
    assert len(selected)==1
    for job in jobs:
        if job.device_id!=device_id:repo.abandon(job)
    assert repo.complete(selected[0],ProbeResult(ProbeStatus(outcome),.5 if outcome=='SUCCESS' else None),env.rt.auth._now)
    env.clock.now+=31_000_000


def outage(env, address='127.0.0.1'):
    device=create(env,address)
    probe(env,'NO_RESPONSE',device['id']);probe(env,'NO_RESPONSE',device['id'])
    with env.rt.engine.connect() as c:
        return c.scalar(select(m.alerts.c.id).where(m.alerts.c.device_id==device['id']))


def test_public_read_and_acknowledgement_are_bounded_db_work(env):
    identifier=outage(env)
    before=fingerprint(env,tables=(m.devices,m.icmp_monitoring_state,m.icmp_checks,m.transitions))
    def worker_only(*args):assert current_thread().name.startswith('nm-auth-db')
    event.listen(env.rt.engine,'before_cursor_execute',worker_only)
    try:
        value=env.client.get(f'/alerts/{identifier}')
        assert value.status_code==200
        expected=value.json()
        assert set(expected)==PUBLIC
        assert expected==dict(id=1,device_id=1,transition_id=1,created_at=32_000_000,
            status='OPEN',acknowledged_at=None,acknowledged_by_id=None,resolved_at=None,
            device=dict(name='Lab router',ipv4_address='127.0.0.1',deleted_at=None))
        assert env.client.get('/alerts').json()=={'alerts':[expected],'next_after_id':None}
        response=env.request('POST','/alerts/1/acknowledge',{})
        assert response.status_code==200
        assert response.json()==expected|dict(status='ACKNOWLEDGED',acknowledged_at=env.clock.now,acknowledged_by_id=1)
    finally:event.remove(env.rt.engine,'before_cursor_execute',worker_only)
    assert fingerprint(env,tables=(m.devices,m.icmp_monitoring_state,m.icmp_checks,m.transitions))==before
    assert_no_private_response(env,response)
    assert_no_private_response(env,value)


def test_outage_ack_recovery_and_new_episode(env):
    outage(env)
    response=env.request('POST','/alerts/1/acknowledge',{})
    assert response.status_code==200
    acknowledged=response.json()
    probe(env,'NO_RESPONSE')
    assert env.client.get('/alerts/1').json()==acknowledged
    probe(env,'SUCCESS')
    recovered=env.client.get('/alerts/1').json()
    assert recovered['status']=='RESOLVED'
    assert recovered['acknowledged_at']==acknowledged['acknowledged_at']
    assert recovered['acknowledged_by_id']==1 and recovered['resolved_at']>=recovered['acknowledged_at']
    assert env.request('POST','/alerts/1/acknowledge',{}).status_code==409
    probe(env,'NO_RESPONSE');probe(env,'NO_RESPONSE')
    alerts=env.client.get('/alerts').json()['alerts']
    assert [a['status'] for a in alerts]==['RESOLVED','OPEN']
    assert alerts[0]['id']!=alerts[1]['id'] and alerts[1]['acknowledged_at'] is None


def test_injected_scheduler_and_http_ack_complete_the_sprint_alert_cycle(env):
    # Deterministic injected probes and ASGI HTTP, not physical network or TLS evidence.
    create(env)
    class ScriptedProbe:
        outcomes=iter(['SUCCESS','NO_RESPONSE','NO_RESPONSE','SUCCESS'])
        async def probe(self,ticket):
            outcome=next(self.outcomes)
            return ProbeResult(ProbeStatus(outcome),.5 if outcome=='SUCCESS' else None)
        async def aclose(self):pass
    async def scenario():
        monitor=IcmpScheduler(MonitoringRepository(env.rt.engine),env.rt.database_executor.run,
            ScriptedProbe(),SchedulerLease(env.rt.engine.url.database),MonitoringSettings(True,1),env.rt.auth._now)
        monitor.lease.acquire()
        try:
            await env.rt.database_executor.run(monitor.repository.recover)
            for step in range(4):
                await monitor.run_once();assert len(monitor.tasks)==1
                await asyncio.gather(*tuple(monitor.tasks.values()))
                assert not monitor.failed
                if step==2:
                    response=await asyncio.to_thread(env.request,'POST','/alerts/1/acknowledge',{})
                    assert response.status_code==200 and response.json()['status']=='ACKNOWLEDGED'
                env.clock.now+=31_000_000
        finally:await monitor.aclose()
    asyncio.run(scenario())
    current=env.client.get('/alerts/1').json()
    assert current['status']=='RESOLVED' and current['acknowledged_by_id']==1
    assert current['resolved_at']>current['acknowledged_at']
    with env.rt.engine.connect() as c:
        assert c.scalar(select(m.devices.c.availability_status))=='UP'
        assert c.scalar(select(m.icmp_monitoring_state.c.consecutive_failures))==0
        assert c.scalar(select(func.count()).select_from(m.icmp_checks))==4
        assert c.scalar(select(func.count()).select_from(m.alerts))==1


@pytest.mark.parametrize('state',['OPEN','ACKNOWLEDGED','RESOLVED'])
def test_both_roles_read_status_filtered_pages(env,state):
    outage(env)
    env.request('POST','/alerts/1/acknowledge',{})
    outage(env,'127.0.0.2')
    probe(env,'SUCCESS',2)
    outage(env,'127.0.0.3')
    env.client.cookies.clear();assert login(env.client,'viewer').status_code==200
    result=env.client.get('/alerts?status='+state)
    assert result.status_code==200
    assert [a['status'] for a in result.json()['alerts']]==[state]
    assert_no_private_response(env,result)
    first=env.client.get('/alerts?limit=1').json()
    second=env.client.get('/alerts?limit=1&after_id='+str(first['next_after_id'])).json()
    last=env.client.get('/alerts?limit=1&after_id='+str(second['next_after_id'])).json()
    assert [first['alerts'][0]['id'],second['alerts'][0]['id'],last['alerts'][0]['id']]==[1,2,3]
    assert last['next_after_id'] is None
    assert env.client.get('/alerts/1').status_code==200
    assert env.client.get('/alerts?status='+state+'&after_id=3').json()=={'alerts':[],'next_after_id':None}


@pytest.mark.parametrize('identity',['anonymous','viewer'])
def test_acknowledgement_permissions_no_change(env,identity):
    outage(env);env.client.cookies.clear();proof='missing'
    if identity=='viewer':proof=login(env.client,'viewer').json()['csrf_token']
    before=fingerprint(env)
    response=env.request('POST','/alerts/1/acknowledge',{},headers={'X-CSRF-Token':proof})
    assert response.status_code==(401 if identity=='anonymous' else 403)
    assert fingerprint(env)==before
    assert_no_private_response(env,response)
    if identity=='anonymous':
        assert env.client.get('/alerts').status_code==401
        assert env.client.get('/alerts/1').status_code==401


@pytest.mark.parametrize('change',['revoked','disabled','expired'])
def test_invalid_live_session_denies_all_alert_routes(env,change):
    outage(env)
    with env.rt.engine.begin() as c:
        if change=='revoked':c.execute(m.auth_sessions.update().values(revoked_at_us=env.clock.now))
        elif change=='disabled':c.execute(m.users.update().where(m.users.c.id==1).values(enabled=False))
    if change=='expired':env.clock.now+=1_800_000_000
    before=fingerprint(env)
    for method,path in [('GET','/alerts'),('GET','/alerts/1'),('POST','/alerts/1/acknowledge')]:
        # Explicit fixture cookie keeps each rejection independent of cookie clearing.
        result=env.request(method,path,{} if method=='POST' else None,
            headers={'Cookie':env.rt.settings.session_cookie_name+'='+env.token})
        assert result.status_code==401
        assert_no_private_response(env,result)
    assert fingerprint(env)==before


@pytest.mark.parametrize('violation',['csrf','origin','host'])
def test_security_boundary_precedes_acknowledgement(env,violation):
    outage(env);before=fingerprint(env)
    bad={'csrf':{'X-CSRF-Token':'wrong'},'origin':{'Origin':'http://other.invalid'},'host':{'Host':'other.invalid'}}[violation]
    response=env.request('POST','/alerts/1/acknowledge',{},headers=bad)
    assert response.status_code==(400 if violation=='host' else 403)
    assert fingerprint(env)==before
    assert_no_private_response(env,response)


def test_strict_queries_ids_body_and_server_owned_fields(env):
    outage(env);before=fingerprint(env)
    for query in ['limit=0','limit=101','limit=true','limit=01','after_id=-1','after_id=9223372036854775808',
                  'status=','status=open','status=UNKNOWN','status=OPEN&status=RESOLVED','limit=1&limit=2','unknown=1']:
        assert env.client.get('/alerts?'+query).status_code==422
    for value in ['0','-1','01','true','9223372036854775808']:
        assert env.client.get('/alerts/'+value).status_code==422
        assert env.request('POST','/alerts/'+value+'/acknowledge',{}).status_code==422
    assert env.client.get('/alerts/1?status=OPEN').status_code==422
    assert env.request('POST','/alerts/1/acknowledge?unknown=1',{}).status_code==422
    headers={'Origin':env.rt.settings.external_origin,'X-CSRF-Token':env.proof,'Content-Type':'application/json'}
    for raw in [b'',b'{',b'[]',b'null',b'{"status":"ACKNOWLEDGED"}',b'{"acknowledged_by_id":2}',
                b'{"acknowledged_at":1}',b'{"device_id":2}',b'{"x":1,"x":2}',b'{"x":NaN}',b'\xff']:
        result=env.client.post('/alerts/1/acknowledge',content=raw,headers=headers)
        assert result.status_code==422
        assert_no_private_response(env,result)
    assert env.client.post('/alerts/1/acknowledge',content=b'x'*4097,headers=headers).status_code==413
    assert env.client.post('/alerts/1/acknowledge',content=b'{}',headers=headers|{'Content-Type':'text/plain'}).status_code==415
    assert env.client.post('/alerts/1/acknowledge',content=b'{}',headers=list(headers.items())+[('Content-Type','application/json')]).status_code==415
    assert fingerprint(env)==before


def test_unknown_conflicting_and_unsupported_lifecycle_requests(env):
    outage(env)
    assert env.client.get('/alerts/999').status_code==404
    assert env.request('POST','/alerts/999/acknowledge',{}).status_code==404
    assert env.request('POST','/alerts/1/acknowledge',{}).status_code==200
    before=fingerprint(env)
    response=env.request('POST','/alerts/1/acknowledge',{})
    assert response.status_code==409 and response.json()=={'detail':'conflict'}
    assert fingerprint(env)==before
    for method,path in [('PATCH','/alerts/1'),('DELETE','/alerts/1'),('GET','/alerts/1/acknowledge')]:
        assert env.client.request(method,path,headers={'Origin':env.rt.settings.external_origin}).status_code==405


def test_soft_deleted_history_and_reused_ip_stay_bound_to_original_device(env):
    outage(env)
    assert env.request('DELETE','/devices/1',{}).status_code==200
    replacement=create(env,name='Replacement')
    assert replacement['id']==2
    result=env.client.get('/alerts/1').json()
    assert result['device_id']==1 and result['device']['name']=='Lab router'
    assert result['device']['deleted_at'] is not None
    assert env.client.get('/alerts').json()['alerts']==[result]
    assert env.request('POST','/alerts/1/acknowledge',{}).status_code==200
    with env.rt.engine.connect() as c:
        assert c.scalar(select(m.alerts.c.device_id))==1
        assert c.scalar(select(m.devices.c.availability_status).where(m.devices.c.id==2))=='UNKNOWN'


@pytest.mark.parametrize('stage',['statement','commit'])
def test_native_storage_failures_are_generic_and_atomic(env,monkeypatch,caplog,stage):
    outage(env);before=fingerprint(env);dirty=[False]
    execute,commit=env.rt.engine.dialect.do_execute,env.rt.engine.dialect.do_commit
    def fail(cursor,statement,parameters,context=None):
        if statement.startswith('UPDATE alerts '):
            dirty[0]=True
            if stage=='statement':raise sqlite3.OperationalError('test-only private exception sentinel')
        return execute(cursor,statement,parameters,context)
    def fail_commit(connection):
        if dirty[0] and stage=='commit':raise sqlite3.OperationalError('test-only private exception sentinel')
        return commit(connection)
    with monkeypatch.context() as patch:
        patch.setattr(env.rt.engine.dialect,'do_execute',fail)
        patch.setattr(env.rt.engine.dialect,'do_commit',fail_commit)
        result=env.request('POST','/alerts/1/acknowledge',{})
    assert result.status_code==503 and result.json()=={'detail':'service_unavailable'}
    assert fingerprint(env)==before
    assert_no_private_response(env,result)
    assert 'private exception sentinel' not in caplog.text
    assert env.rt.engine._writer_admission.snapshot()['owner']==0
