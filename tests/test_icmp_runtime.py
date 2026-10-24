"""Bounded scheduling/process admission, cross-process ownership and shutdown."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import subprocess
import sys
from threading import Event

from alembic import command
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import select,func

from network_monitoring.application.icmp import ProbeResult,ProbeStatus
from network_monitoring.application.icmp_scheduler import IcmpScheduler
from network_monitoring.application.monitoring import MonitoringSettings,MonitoringError,ProbeTicket
from network_monitoring.infrastructure.auth.database_work import DatabaseExecutor
from network_monitoring.infrastructure.icmp_runtime import ProbeProcesses,SchedulerLease,worker_python,worker_environment
from network_monitoring.infrastructure.persistence import models as m
from network_monitoring.infrastructure.security.config import SecuritySettings
from network_monitoring.main import create_app,RAW_PEER_CONTRACT
from test_icmp_monitoring import db,OWNER,apply,state,ticket


class GatedProbe:
    def __init__(self):
        self.started=Event()
        self.release=asyncio.Event()
        self.active=0
        self.maximum=0
        self.closed=False
    async def probe(self,ticket):
        self.active+=1;self.maximum=max(self.maximum,self.active);self.started.set()
        try:
            await self.release.wait()
            return ProbeResult(ProbeStatus.SUCCESS,1.0)
        finally:self.active-=1
    async def aclose(self):self.closed=True;self.release.set()


@pytest.mark.parametrize('field,value', [('concurrency',0),('concurrency',21),('concurrency',True),
    ('timeout_s',0),('timeout_s',61),('timeout_s',True),('timeout_s',float('nan')),('enabled','true')])
def test_settings_are_finite_and_bounded(field,value):
    with pytest.raises(ValueError,match='invalid_monitoring_configuration'):MonitoringSettings(**{field:value})


def test_worker_environment_excludes_auth_and_agent_credentials(monkeypatch):
    monkeypatch.setenv('NM_AUTH_SECRET','test-only-do-not-transfer')
    monkeypatch.setenv('SNMP_COMMUNITY','test-only-do-not-transfer')
    monkeypatch.setenv('SSH_AUTH_SOCK','test-only-do-not-transfer')
    environment=worker_environment()
    assert not {'NM_AUTH_SECRET','SNMP_COMMUNITY','SSH_AUTH_SOCK'} & environment.keys()
    assert environment['PYTHONPATH']


def test_same_process_owner_conflict_and_release(db):
    first,second=SchedulerLease(db.path),SchedulerLease(db.path)
    first.acquire()
    try:
        with pytest.raises(MonitoringError,match='monitoring_owner_unavailable'):second.acquire()
    finally:first.release()
    second.acquire();second.release()


@pytest.mark.parametrize('crash',[False,True])
def test_cross_process_owner_and_crash_release(db,tmp_path,crash):
    script=tmp_path/'owner.py'
    script.write_text('''import sys
from network_monitoring.infrastructure.icmp_runtime import SchedulerLease
lease=SchedulerLease(sys.argv[1]);lease.acquire()
print('READY',flush=True)
input()
lease.release()
''')
    process=subprocess.Popen([worker_python(),str(script),str(db.path)],stdin=subprocess.PIPE,stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,text=True,env=worker_environment())
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            assert pool.submit(process.stdout.readline).result(timeout=5).strip()=='READY'
        other=SchedulerLease(db.path)
        with pytest.raises(MonitoringError):other.acquire()
        if crash:process.kill()
        else:process.stdin.write('\n');process.stdin.flush()
        process.wait(timeout=5)
        other.acquire();other.release()
    finally:
        if process.poll() is None:process.kill();process.wait(timeout=5)
        process.stdin.close();process.stdout.close()


def test_scheduler_caps_work_no_overlap_and_shutdown_releases_claims(db):
    with db.engine.begin() as c:
        for n in range(2,5):
            c.execute(m.devices.insert().values(id=n,name='lab',ipv4_address=2130706433+n))
            c.execute(m.configurations.insert().values(device_id=n,icmp_interval_seconds=1,snmp_interval_seconds=60))
    async def scenario():
        executor=DatabaseExecutor();probe=GatedProbe()
        monitor=IcmpScheduler(db.repo,executor.run,probe,SchedulerLease(db.path),MonitoringSettings(True,2),db.clock)
        try:
            # Drive central ticks deterministically, without a timing-dependent loop.
            monitor.lease.acquire();await executor.run(db.repo.recover)
            await monitor.run_once()
            assert await asyncio.to_thread(probe.started.wait,3)
            assert len(monitor.tasks)==2
            await monitor.run_once();assert len(monitor.tasks)==2
            db.clock.now+=100_000_000
            await monitor.run_once();assert len(monitor.tasks)==2
            await monitor.aclose()
            assert probe.maximum<=2 and probe.active==0 and not monitor.tasks
        finally:
            await monitor.aclose();await executor.aclose()
        with db.engine.connect() as c:
            assert c.scalar(select(func.count()).select_from(m.icmp_monitoring_state).where(m.icmp_monitoring_state.c.claim_owner.is_not(None)))==0
            assert c.scalar(select(func.count()).select_from(m.icmp_checks))==0
        lease=SchedulerLease(db.path);lease.acquire();lease.release()
    asyncio.run(scenario())


def test_cancelled_close_still_drains_and_releases_ownership(db):
    async def scenario():
        executor=DatabaseExecutor();probe=GatedProbe()
        monitor=IcmpScheduler(db.repo,executor.run,probe,SchedulerLease(db.path),MonitoringSettings(True,1),db.clock)
        await monitor.start()
        assert await asyncio.to_thread(probe.started.wait,3)
        closing=asyncio.create_task(monitor.aclose())
        # Signal from the actual runner close, then cancel the caller, not native work.
        entered,release=asyncio.Event(),asyncio.Event()
        close=probe.aclose
        async def gated_close():entered.set();await release.wait();await close()
        probe.aclose=gated_close
        await asyncio.wait_for(entered.wait(),3)
        closing.cancel();release.set()
        with pytest.raises(asyncio.CancelledError):await closing
        assert not monitor.tasks and executor._active==0
        await executor.aclose()
        lease=SchedulerLease(db.path);lease.acquire();lease.release()
    asyncio.run(scenario())


@pytest.mark.parametrize('output', ["print('not-json')", "print('x'*600)", "print('{\"status\":\"SUCCESS\",\"rtt_ms\":true}')",
    "print('{\"status\":\"NO_RESPONSE\",\"status\":\"SUCCESS\",\"rtt_ms\":1}')"])
def test_malformed_worker_results_are_execution_errors(output):
    async def scenario():
        runner=ProbeProcesses(MonitoringSettings(True,1,.01),command=[sys.executable,'-c',output])
        value=await runner.probe(ProbeTicket(1,2130706433,0,1,OWNER,1))
        assert value.status is ProbeStatus.EXECUTION_ERROR and value.detail==''
        assert runner.active==0 and not runner.processes
        await runner.aclose()
    asyncio.run(scenario())


def test_real_worker_deadline_is_execution_error_not_nonresponse():
    async def scenario():
        runner=ProbeProcesses(MonitoringSettings(True,1,.001),command=[sys.executable,'-c','import threading;threading.Event().wait(30)'])
        value=await asyncio.wait_for(runner.probe(ProbeTicket(1,2130706433,0,1,OWNER,1)),5)
        assert value.status is ProbeStatus.EXECUTION_ERROR and runner.active==0 and not runner.processes
        await runner.aclose()
    asyncio.run(scenario())


def test_cancelled_probe_reaps_child_before_releasing_capacity(monkeypatch):
    async def scenario():
        started=asyncio.Event();children=[];spawn=asyncio.create_subprocess_exec
        async def observed_spawn(*args,**kwargs):
            child=await spawn(*args,**kwargs);children.append(child);started.set();return child
        monkeypatch.setattr(asyncio,'create_subprocess_exec',observed_spawn)
        runner=ProbeProcesses(MonitoringSettings(True,1),command=[sys.executable,'-c','import threading;threading.Event().wait(30)'])
        pending=asyncio.create_task(runner.probe(ProbeTicket(1,2130706433,0,1,OWNER,1)))
        await asyncio.wait_for(started.wait(),3)
        pending.cancel()
        with pytest.raises(asyncio.CancelledError):await pending
        assert children[0].returncode is not None and runner.active==0 and not runner.processes
        await runner.aclose()
    asyncio.run(scenario())


def test_tracked_pid_is_the_worker_not_a_windows_venv_redirector(monkeypatch):
    async def scenario():
        children=[];spawn=asyncio.create_subprocess_exec
        async def observed(*args,**kwargs):
            child=await spawn(*args,**kwargs);children.append(child);return child
        monkeypatch.setattr(asyncio,'create_subprocess_exec',observed)
        runner=ProbeProcesses(MonitoringSettings(True,1),command=[sys.executable,'-c',
            "import os,json;print(json.dumps(dict(status='SUCCESS',rtt_ms=os.getpid())))"])
        value=await runner.probe(ProbeTicket(1,2130706433,0,1,OWNER,1))
        assert value.status is ProbeStatus.SUCCESS and value.rtt_ms==children[0].pid
        assert children[0].returncode==0 and runner.active==0
        await runner.aclose()
    asyncio.run(scenario())


def test_enabled_runtime_health_and_clean_shutdown(db,monkeypatch):
    from network_monitoring.infrastructure.auth import runtime
    probe=GatedProbe();monkeypatch.setattr(runtime,'ProbeProcesses',lambda _:probe)
    settings=SecuritySettings('local-development','http://127.0.0.1:8000','127.0.0.1',(),False,bytes(range(32)))
    app=create_app(settings=settings,database_path=db.path,transport_contract=RAW_PEER_CONTRACT,
        monitoring_settings=MonitoringSettings(True,1))
    with TestClient(app) as client:
        assert probe.started.wait(3)
        assert client.get('/health').json()=={'status':'ok'}
        assert app.state.auth_runtime.monitoring is not None
    rt=app.state.auth_runtime
    assert probe.closed and rt.database_executor._active==0 and rt.database_executor._closed
    assert not rt.monitoring.tasks
    lease=SchedulerLease(db.path);lease.acquire();lease.release()


def test_monitoring_failure_is_visible_and_generic(db,monkeypatch):
    from network_monitoring.infrastructure.auth import runtime
    entered=Event()
    def fail(*args):entered.set();raise MonitoringError('monitoring_storage_unavailable')
    monkeypatch.setattr(runtime.MonitoringRepository,'claim',fail)
    app=create_app(settings=SecuritySettings('local-development','http://127.0.0.1:8000','127.0.0.1',(),False,bytes(range(32))),
        database_path=db.path,transport_contract=RAW_PEER_CONTRACT,monitoring_settings=MonitoringSettings(True,1))
    with TestClient(app) as client:
        assert entered.wait(3)
        async def finished():await app.state.auth_runtime.monitoring.loop_task
        client.portal.call(finished)
        response=client.get('/health')
        assert response.status_code==503 and response.json()=={'status':'unavailable'}


def test_monitoring_requires_explicit_migration_but_old_auth_schema_stays_supported(db):
    from network_monitoring.infrastructure.auth.runtime import open_engine
    command.downgrade(db.cfg,'0002')
    compatible=open_engine(db.path);compatible.dispose()
    app=create_app(settings=SecuritySettings('local-development','http://127.0.0.1:8000','127.0.0.1',(),False,bytes(range(32))),
        database_path=db.path,transport_contract=RAW_PEER_CONTRACT,monitoring_settings=MonitoringSettings(True,1))
    with pytest.raises(Exception,match='storage_unavailable'):
        with TestClient(app):pass
    command.upgrade(db.cfg,'head')
