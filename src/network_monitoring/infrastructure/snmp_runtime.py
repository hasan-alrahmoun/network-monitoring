"""Native SNMP workers and a single lease shared by independent schedulers."""
import asyncio
from dataclasses import asdict, replace
import json
import os
import sys

from network_monitoring.application.icmp_scheduler import drained
from network_monitoring.application.snmp import SnmpConfig, SnmpResult, SnmpStatus
from .icmp_runtime import worker_environment, worker_python, unique_result
from .snmp import _worker_result
from .snmp_collection_worker import MAX_OUTPUT, MAX_INTERFACES
from .snmp_vault import VaultError


def collection_result(data, config):
    if type(data) is not dict or type(data.get('interfaces')) is not dict:
        raise ValueError('invalid_snmp_result')
    rows = data['interfaces']
    if len(rows) > MAX_INTERFACES:
        raise ValueError('invalid_snmp_result')
    indices = []
    for key in rows:
        if (type(key) is not str or not key.isascii() or not key.isdecimal() or
                len(key) > 10 or str(int(key)) != key or not 1 <= int(key) <= 2147483647):
            raise ValueError('invalid_snmp_result')
        indices.append(int(key))
    result = _worker_result(data, replace(config, indices=tuple(indices)))
    if any(row['ifDescr'] is not None and len(row['ifDescr'].encode('utf-8')) > 1024
           for row in result.interfaces.values()):
        raise ValueError('invalid_snmp_result')
    # Diagnostic text is never needed in persistence or HTTP output.
    return replace(result, detail='')


class SnmpProcesses:
    def __init__(self, settings, vault, *, command=None, port=161):
        self.settings, self.vault, self.command = settings, vault, command
        self.port = port
        self.processes = set()
        self.active = 0
        self.closed = False

    async def probe(self, ticket):
        error = SnmpResult(SnmpStatus.EXECUTION_ERROR)
        if self.closed or self.active >= self.settings.concurrency:
            return error
        self.active += 1
        process = None
        try:
            try:
                community = self.vault.resolve(ticket.reference)
            except VaultError:
                return error
            config = SnmpConfig(ticket.target, community, port=self.port, total_timeout=self.settings.total_timeout)
            from .snmp import validate
            validate(config)
            args = list(self.command or [worker_python(), '-m',
                'network_monitoring.infrastructure.snmp_collection_worker', str(os.getpid())])
            async with asyncio.timeout(self.settings.total_timeout):
                creation = asyncio.create_task(asyncio.create_subprocess_exec(*args,
                    stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.DEVNULL, env=worker_environment()))
                try:
                    process = await asyncio.shield(creation)
                except asyncio.CancelledError:
                    process = await drained(creation)
                    raise
                self.processes.add(process)
                if self.closed:
                    return error
                process.stdin.write(json.dumps(asdict(config)).encode('utf-8'))
                await process.stdin.drain()
                process.stdin.close()
                await process.stdin.wait_closed()
                output = bytearray()
                while len(output) <= MAX_OUTPUT:
                    chunk = await process.stdout.read(min(65536, MAX_OUTPUT+1-len(output)))
                    if not chunk:
                        break
                    output.extend(chunk)
                if len(output) > MAX_OUTPUT:
                    return error
                await process.wait()
                if process.returncode or not self.vault.unchanged():
                    return error
                return collection_result(json.loads(output, object_pairs_hook=unique_result), config)
        except asyncio.CancelledError:
            raise
        except Exception:
            return error
        finally:
            try:
                if process is not None:
                    if process.returncode is None:
                        try:
                            process.kill()
                        except ProcessLookupError:
                            pass
                    await drained(asyncio.create_task(process.wait()))
            finally:
                self.processes.discard(process)
                self.active -= 1

    async def aclose(self):
        self.closed = True
        for process in tuple(self.processes):
            if process.returncode is None:
                try:
                    process.kill()
                except ProcessLookupError:
                    pass
        if self.processes:
            await asyncio.gather(*(p.wait() for p in tuple(self.processes)))


class SharedLeaseMember:
    """Schedulers drain independently; only their containing group owns the lock."""
    def acquire(self):
        pass

    def release(self):
        pass


class MonitoringGroup:
    def __init__(self, lease, schedulers, vault=None):
        self.lease, self.schedulers, self.vault = lease, schedulers, vault
        self.close_task = None
        self.owned = False

    @property
    def failed(self):
        return any(scheduler.failed for scheduler in self.schedulers)

    async def start(self):
        task = asyncio.create_task(self._start())
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            try:
                await drained(task)
            finally:
                await self.aclose()
            raise

    async def _start(self):
        await asyncio.to_thread(self.lease.acquire)
        self.owned = True
        try:
            for scheduler in self.schedulers:
                await scheduler.start()
        except BaseException:
            await self.aclose()
            raise

    async def _close(self):
        # Stop both admission loops before beginning either drain.
        for scheduler in self.schedulers:
            scheduler.stopping = True
            scheduler.wake.set()
        results = await asyncio.gather(*(s.aclose() for s in self.schedulers), return_exceptions=True)
        # Never release ownership if a native worker/persistence drain failed.
        if any(isinstance(result, BaseException) for result in results):
            raise RuntimeError('monitoring_shutdown_failed')
        if self.vault is not None:
            self.vault.close()
        if self.owned:
            await asyncio.to_thread(self.lease.release)
            self.owned = False

    async def aclose(self):
        if self.close_task is None:
            self.close_task = asyncio.create_task(self._close())
        await drained(self.close_task)
