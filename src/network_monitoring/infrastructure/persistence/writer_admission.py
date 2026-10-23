"""Engine-local FIFO writer turns, inside the already admitted native DB jobs.

One owner plus waiters <=32; no extra executor/HTTP queue. Waiting has a separate
five-second deadline, never alters SQLite's busy timeout, and never cancels a
native transaction. Fairness starts at ticket enqueue, not HTTP request entry.
"""
import asyncio
from collections import deque
from threading import Condition
from time import monotonic

from sqlalchemy.exc import SQLAlchemyError


class WriterAdmissionError(SQLAlchemyError):
    def __init__(self):
        super().__init__('writer_admission_unavailable')


class WriterAdmission:
    CAPACITY = 32
    WAIT_TIMEOUT_S = 5.0

    def __init__(self):
        self._condition = Condition()
        self._queue = deque()
        self._owner = None

    def acquire(self):
        deadline = monotonic() + self.WAIT_TIMEOUT_S
        ticket = object()
        with self._condition:
            if len(self._queue) + (self._owner is not None) >= self.CAPACITY:
                raise WriterAdmissionError()
            # Production writers run in DatabaseExecutor. Refuse a contended
            # synchronous misuse from an event loop instead of blocking it.
            if self._owner is not None or self._queue:
                try:
                    asyncio.get_running_loop()
                except RuntimeError:
                    pass
                else:
                    raise WriterAdmissionError()
            self._queue.append(ticket)
            try:
                while True:
                    remaining = deadline - monotonic()
                    if remaining <= 0:
                        raise WriterAdmissionError()
                    if self._owner is None and self._queue[0] is ticket:
                        self._queue.popleft()
                        self._owner = ticket
                        return ticket
                    self._condition.wait(remaining)
            except BaseException:
                self._queue.remove(ticket)
                self._condition.notify_all()
                raise

    def release(self, ticket):
        with self._condition:
            if self._owner is not ticket:
                raise RuntimeError('invalid_writer_admission_release')
            self._owner = None
            self._condition.notify_all()

    def snapshot(self):
        with self._condition:
            return {'owner': int(self._owner is not None), 'waiting': len(self._queue),
                    'capacity': self.CAPACITY, 'wait_timeout_s': self.WAIT_TIMEOUT_S}
