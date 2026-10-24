"""One central bounded scheduler; all DB operations use the injected executor."""
import asyncio
import logging
import secrets


async def drained(task):
    cancelled=False
    while True:
        try:
            value=await asyncio.shield(task)
            break
        except asyncio.CancelledError:
            if task.cancelled():raise
            cancelled=True
    if cancelled:raise asyncio.CancelledError
    return value


class IcmpScheduler:
    def __init__(self,repository,db_work,probe,lease,settings,clock):
        self.repository,self.db_work,self.probe,self.lease=repository,db_work,probe,lease
        self.settings,self.clock=settings,clock
        self.owner=secrets.token_hex(16)
        self.tasks={}
        self.stopping=False
        self.failed=False
        self.wake=asyncio.Event()
        self.loop_task=None
        self.close_task=None

    async def start(self):
        task=asyncio.create_task(self._start())
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            try:await drained(task)
            finally:await self.aclose()
            raise

    async def _start(self):
        await asyncio.to_thread(self.lease.acquire)
        try:
            await self.db_work(self.repository.recover)
            self.loop_task=asyncio.create_task(self._loop())
        except BaseException:
            await asyncio.to_thread(self.lease.release)
            raise

    def _fail(self):
        self.failed=True
        self.stopping=True
        self.wake.set()
        logging.getLogger(__name__).error('icmp_monitoring_unavailable')

    async def run_once(self):
        if self.stopping:return
        free=self.settings.concurrency-len(self.tasks)
        if free<=0:return
        tickets=await self.db_work(self.repository.claim,self.owner,free,self.clock,tuple(self.tasks))
        for ticket in tickets:
            if self.stopping:
                await self.db_work(self.repository.abandon,ticket)
            else:
                self.tasks[ticket.device_id]=asyncio.create_task(self._execute(ticket))

    async def _loop(self):
        while not self.stopping:
            try:await self.run_once()
            except Exception:
                self._fail()
                return
            if self.stopping:return
            self.wake.clear()
            try:
                await asyncio.wait_for(self.wake.wait(),self.settings.tick_s)
            except TimeoutError:pass

    async def _execute(self,ticket):
        try:
            result=await self.probe.probe(ticket)
            if not self.stopping:
                await self.db_work(self.repository.complete,ticket,result,self.clock)
        except Exception:self._fail()
        finally:
            try:await self.db_work(self.repository.abandon,ticket)
            except Exception:self._fail()
            self.tasks.pop(ticket.device_id,None)
            self.wake.set()

    async def _close(self):
        self.stopping=True
        self.wake.set()
        if self.loop_task is not None:await self.loop_task
        await self.probe.aclose()
        if self.tasks:await asyncio.gather(*tuple(self.tasks.values()),return_exceptions=False)
        await asyncio.to_thread(self.lease.release)

    async def aclose(self):
        if self.close_task is None:self.close_task=asyncio.create_task(self._close())
        await drained(self.close_task)
