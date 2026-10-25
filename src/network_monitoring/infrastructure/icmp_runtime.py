"""Cross-process ownership and finite, killable ICMP adapter processes."""
import asyncio
import json
import os
from pathlib import Path
import sys
from threading import Lock

from network_monitoring.application.icmp import ProbeResult,ProbeStatus
from network_monitoring.application.icmp_scheduler import drained
from network_monitoring.application.monitoring import MonitoringError,safe_result

_owners=set()
_owner_guard=Lock()


def worker_environment():
    # Windows venv python.exe is a redirector with a different PID from the
    # actual interpreter. Launch the native executable so kill/wait owns the
    # worker itself, preserving the parent's verified module/dependency paths.
    allowed={'SYSTEMROOT','WINDIR','PATH','TEMP','TMP','TMPDIR','LANG','LC_ALL','LC_CTYPE'}
    return {key:value for key,value in os.environ.items() if key.upper() in allowed} | {
        'PYTHONPATH':os.pathsep.join(p for p in sys.path if p),'PYTHONIOENCODING':'utf-8'}


def worker_python():
    return sys._base_executable if sys.platform=='win32' else sys.executable


def unique_result(pairs):
    result={}
    for key,value in pairs:
        if key in result:raise ValueError('invalid_worker_result')
        result[key]=value
    return result


class SchedulerLease:
    def __init__(self,database,*,namespace="icmp"):
        self.path=Path(database).resolve()
        self.handle=None
        self.namespace=namespace
        self.key=(self.path,namespace)

    def acquire(self):
        with _owner_guard:
            if self.key in _owners:raise MonitoringError('monitoring_owner_unavailable')
            _owners.add(self.key)
        handle=None
        try:
            handle=self.path.with_name(self.path.name+'.'+self.namespace+'-owner.lock').open('a+b')
            handle.seek(0,2)
            if handle.tell()==0:handle.write(b'0');handle.flush()
            handle.seek(0)
            if sys.platform=='win32':
                import msvcrt
                msvcrt.locking(handle.fileno(),msvcrt.LK_NBLCK,1)
            elif sys.platform=='linux':
                import fcntl
                fcntl.flock(handle,fcntl.LOCK_EX|fcntl.LOCK_NB)
            else:raise OSError('unsupported_monitoring_platform')
            self.handle=handle
        except BaseException:
            if handle is not None:handle.close()
            with _owner_guard:_owners.discard(self.key)
            raise MonitoringError('monitoring_owner_unavailable') from None

    def release(self):
        if self.handle is None:return
        handle,self.handle=self.handle,None
        # close releases the OS lock even after a crash. Never unlink the lock
        # file: replacing its inode could permit a second concurrent owner.
        handle.close()
        with _owner_guard:_owners.discard(self.key)


class ProbeProcesses:
    def __init__(self,settings,*,command=None):
        self.settings=settings
        self.command=command
        self.processes=set()
        self.active=0
        self.closed=False

    async def probe(self,ticket):
        error=ProbeResult(ProbeStatus.EXECUTION_ERROR)
        if self.closed or self.active>=self.settings.concurrency:return error
        self.active+=1
        process=None
        try:
            args=list(self.command or [sys.executable,'-m','network_monitoring.infrastructure.icmp_worker',
                ticket.target,str(self.settings.timeout_s),str(os.getpid())])
            if args[0]==sys.executable:args[0]=worker_python()
            async with asyncio.timeout(self.settings.timeout_s+2):
                creation=asyncio.create_task(asyncio.create_subprocess_exec(*args,
                    stdin=asyncio.subprocess.DEVNULL,stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.DEVNULL,env=worker_environment()))
                try:process=await asyncio.shield(creation)
                except asyncio.CancelledError:
                    process=await drained(creation)
                    raise
                self.processes.add(process)
                if self.closed:return error
                output=await process.stdout.read(513)
                if len(output)>512:return error
                await process.wait()
                if process.returncode:return error
                data=json.loads(output,object_pairs_hook=unique_result)
                if type(data) is not dict or set(data)!={'status','rtt_ms'}:return error
                return safe_result(ProbeResult(ProbeStatus(data['status']),data['rtt_ms']))
        except asyncio.CancelledError:raise
        except Exception:return error
        finally:
            try:
                if process is not None:
                    if process.returncode is None:
                        try:process.kill()
                        except ProcessLookupError:pass
                    await drained(asyncio.create_task(process.wait()))
            finally:
                self.processes.discard(process)
                self.active-=1

    async def aclose(self):
        self.closed=True
        for process in tuple(self.processes):
            if process.returncode is None:
                try:process.kill()
                except ProcessLookupError:pass
        if self.processes:await asyncio.gather(*(p.wait() for p in tuple(self.processes)))
