"""Private PB-12 pipeline. No payloads or native exception text in diagnostics."""
import asyncio
from dataclasses import dataclass
from ipaddress import IPv4Address
import logging
import socket
import time

from network_monitoring.application.icmp_scheduler import drained
from network_monitoring.infrastructure.icmp_runtime import SchedulerLease
from network_monitoring.infrastructure.syslog import parse_datagram, RECEIVE_BUFFER
from network_monitoring.infrastructure.syslog_interfaces import local_unicast


@dataclass(frozen=True)
class SyslogSettings:
    enabled: bool = False
    bind: str = '127.0.0.1'
    port: int = 5514

    def __post_init__(self):
        try:
            if type(self.bind) is not str:
                raise ValueError
            address = IPv4Address(self.bind)
            if (type(self.enabled) is not bool or address.is_unspecified or address.is_multicast
                    or address.is_reserved or int(address) == 0xffffffff
                    or type(self.port) is not int or not 1 <= self.port <= 65535):
                raise ValueError
        except (ValueError, TypeError):
            raise ValueError('invalid_syslog_configuration') from None

    @classmethod
    def from_environment(cls, environ):
        try:
            enabled = environ.get('NM_SYSLOG_ENABLED', 'false')
            if enabled not in {'true', 'false'}:
                raise ValueError
            return cls(enabled == 'true', environ.get('NM_SYSLOG_BIND', '127.0.0.1'),
                       int(environ.get('NM_SYSLOG_PORT', '5514')))
        except (ValueError, TypeError):
            raise ValueError('invalid_syslog_configuration') from None


@dataclass(frozen=True)
class ReceivedEvent:
    message: object
    received_at: int  # UTC Unix microseconds, observed before parsing/queueing
    monotonic: float


@dataclass
class OperationalCounts:
    received: int = 0
    size_rejected: int = 0
    accepted: int = 0
    malformed: int = 0
    queue_dropped: int = 0
    persistence_failed: int = 0
    shutdown_dropped: int = 0
    committed: int = 0


class SyslogRuntime:
    DRAIN_SECONDS = 5.0

    def __init__(self, repository, db_work, settings, *, test_port=None):
        # Only private tests may request ephemeral ports. Operational settings reject 0.
        if test_port is not None and test_port != 0:
            raise ValueError('invalid_syslog_test_port')
        self.repository, self.db_work, self.settings = repository, db_work, settings
        self.port = settings.port if test_port is None else test_port
        self.lease = SchedulerLease(repository.engine.url.database, namespace='syslog')
        self.queue = asyncio.Queue(maxsize=256)
        self.wake = asyncio.Event()
        self.counts = OperationalCounts()
        self.channel = self.receiver = self.consumer = self.close_task = None
        self.owned = self.stopping = self.failed = self.degraded = False
        self.in_flight = self.held = 0
        self.deadline = None
        self.failure_reason = None
        self._last_diagnostic = float('-inf')

    @property
    def status(self):
        return dict(state='failed' if self.failed else 'stopping' if self.stopping and self.owned else
                    'stopped' if self.stopping or not self.owned else
                    'degraded' if self.degraded else 'running',
                    queued=self.queue.qsize(), in_flight=self.in_flight, held=self.held,
                    failure_reason=self.failure_reason, **vars(self.counts))

    def _diagnostic(self, reason):
        self.failure_reason = reason
        now = time.monotonic()
        if now - self._last_diagnostic >= 60:
            logging.getLogger(__name__).warning(reason)
            self._last_diagnostic = now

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
        try:
            if not local_unicast(self.settings.bind):
                raise RuntimeError('invalid_syslog_configuration')
            await self.db_work(self.repository.require_schema)
            await asyncio.to_thread(self.lease.acquire)
            self.owned = True
            channel = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            self.channel = channel
            # Binding enforces local-interface presence without DNS or interface discovery.
            channel.bind((self.settings.bind, self.port))
            channel.setblocking(False)
            self.address = channel.getsockname()
            self.receiver = asyncio.create_task(self._receive())
            self.consumer = asyncio.create_task(self._consume())
        except BaseException:
            await self.aclose()
            raise RuntimeError('syslog_startup_failed') from None

    def stop_admission(self):
        if not self.stopping:
            self.stopping = True
            self.deadline = time.monotonic() + self.DRAIN_SECONDS
            if self.receiver is not None:
                self.receiver.cancel()
            if self.channel is not None:
                self.channel.close()
            self.wake.set()

    def _terminal(self):
        self.failed = True
        self._diagnostic('syslog_pipeline_failed')
        self.stop_admission()

    async def _receive(self):
        loop = asyncio.get_running_loop()
        try:
            while not self.stopping:
                payload, sender = await loop.sock_recvfrom(self.channel, RECEIVE_BUFFER)
                received_at, observed = time.time_ns() // 1000, time.monotonic()
                if self.stopping:
                    break
                self.counts.received += 1
                if not 1 <= len(payload) <= 2048:
                    self.counts.size_rejected += 1
                    await asyncio.sleep(0)
                    continue
                msg = parse_datagram(payload, sender)
                self.counts.accepted += 1
                self.counts.malformed += int(not msg.parsed)
                try:
                    self.queue.put_nowait(ReceivedEvent(msg, received_at, observed))
                except asyncio.QueueFull:
                    self.counts.queue_dropped += 1
                self.wake.set()
                # sock_recvfrom can complete synchronously under sustained input.
                # Give the consumer and shutdown admission a bounded turn too.
                await asyncio.sleep(0)
        except asyncio.CancelledError:
            if not self.stopping:
                self._terminal()
        except Exception:
            self._terminal()

    def _drop_queue(self):
        while not self.queue.empty():
            self.queue.get_nowait()
            self.counts.shutdown_dropped += 1

    async def _persist(self, batch):
        # Shield the *caller* of DatabaseExecutor.run too: losing that caller
        # would lose the native outcome even though the executor keeps its slot.
        self.in_flight = len(batch)
        self.held = 0
        async def submit():
            # Recheck at actual executor admission, after task scheduling. A busy
            # event loop must not submit a batch beyond the shutdown budget.
            if self.stopping and time.monotonic() >= self.deadline:
                return None
            return await self.db_work(self.repository.insert_batch, tuple(batch))
        task = asyncio.create_task(submit())
        try:
            while True:
                try:
                    result = await asyncio.shield(task)
                    break
                except asyncio.CancelledError:
                    self._terminal()
                    if task.cancelled():
                        raise RuntimeError('syslog_database_job_cancelled') from None
            if result is None:
                self.counts.shutdown_dropped += len(batch)
                return
            self.counts.committed += result
            self.degraded = False
            if not self.failed:
                self.failure_reason = None
        except Exception:
            self.counts.persistence_failed += len(batch)
            self.degraded = True
            self._diagnostic('syslog_persistence_failed')
        finally:
            self.in_flight = 0

    async def _consume(self):
        batch = []
        try:
            while True:
                if self.stopping and time.monotonic() >= self.deadline:
                    self.counts.shutdown_dropped += len(batch)
                    batch.clear()
                    self._drop_queue()
                    return
                while len(batch) < 32 and not self.queue.empty():
                    batch.append(self.queue.get_nowait())
                self.held = len(batch)
                remaining = batch[0].monotonic + 0.1 - time.monotonic() if batch else None
                if batch and (self.stopping or len(batch) == 32 or remaining <= 0):
                    await self._persist(batch)
                    batch.clear()
                    self.held = 0
                    continue
                if self.stopping:
                    return
                self.wake.clear()
                try:
                    await asyncio.wait_for(self.wake.wait(), remaining)
                except TimeoutError:
                    pass
        except BaseException:
            self._terminal()
            self.counts.shutdown_dropped += len(batch)
            self._drop_queue()
        finally:
            self.held = 0

    async def _close(self):
        self.stop_admission()
        if self.receiver is not None:
            await asyncio.gather(self.receiver, return_exceptions=True)
        if self.consumer is not None:
            await self.consumer
        if self.owned:
            await asyncio.to_thread(self.lease.release)
            self.owned = False

    async def aclose(self):
        if self.close_task is None:
            self.close_task = asyncio.create_task(self._close())
        await drained(self.close_task)
