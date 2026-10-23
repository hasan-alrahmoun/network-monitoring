"""Independent, bounded single-process rolling-window login admission."""

from collections import deque
from dataclasses import dataclass
from hashlib import sha256
import hmac
from ipaddress import ip_address
import math
from threading import Lock
from time import monotonic

from .security import validate_username


@dataclass(frozen=True)
class Admission:
    allowed: bool
    code: str = "allowed"
    retry_after: int = 0


class _WindowLimiter:
    def __init__(self, source_limit, global_limit, window, *, usernames=False, clock=monotonic):
        self._source_limit = source_limit
        self._global_limit = global_limit
        self._window = window
        self._username_limit = 5 if usernames else None
        self._clock = clock
        self._lock = Lock()
        self._sources = {}
        self._users = {}
        self._global = deque()

    def admit(self, peer, user_key=None):
        try:
            source = str(ip_address(peer))
        except ValueError:
            raise ValueError("invalid_peer_address") from None
        with self._lock:
            now = self._clock()
            for mapping in (self._sources, self._users):
                for key in list(mapping):
                    window = self._window if mapping is self._sources else 900
                    queue = mapping[key]
                    while queue and queue[0] <= now - window:
                        queue.popleft()
                    if not queue:
                        del mapping[key]
            while self._global and self._global[0] <= now - 60:
                self._global.popleft()
            source_queue = self._sources.get(source, ())
            user_queue = self._users.get(user_key, ()) if user_key is not None else ()
            waits = []
            for queue, limit, window in (
                (source_queue, self._source_limit, self._window),
                (self._global, self._global_limit, 60),
                (user_queue, self._username_limit, 900),
            ):
                if limit is not None and len(queue) >= limit:
                    waits.append(queue[0] + window - now)
            if waits:
                return Admission(False, "rate_limited", max(1, math.ceil(max(waits))))
            if ((source not in self._sources and len(self._sources) >= 1024)
                    or (user_key is not None and user_key not in self._users and len(self._users) >= 1024)):
                return Admission(False, "limiter_saturated", 60)
            self._sources.setdefault(source, deque()).append(now)
            if user_key is not None:
                self._users.setdefault(user_key, deque()).append(now)
            self._global.append(now)
            return Admission(True)


class LoginAdmission:
    """Caller supplies the verified peer, never an untrusted forwarded header.

    Reserve once per credential attempt; None denotes structurally invalid input.
    A subsequent hashing-capacity rejection must not refund this reservation.
    """

    def __init__(self, secret: bytes, *, clock=monotonic):
        if not isinstance(secret, bytes) or not 32 <= len(secret) <= 128:
            raise ValueError("invalid_admission_secret")
        self._secret = secret
        self._credentials = _WindowLimiter(20, 60, 900, usernames=True, clock=clock)
        self._contexts = _WindowLimiter(30, 300, 60, clock=clock)

    def credentials(self, peer: str, username: str | None = None) -> Admission:
        key = None
        if username is not None:
            validate_username(username)
            key = hmac.new(self._secret, b"throttle\0" + username.encode("utf-8"), sha256).digest()
        return self._credentials.admit(peer, key)

    def context(self, peer: str) -> Admission:
        return self._contexts.admit(peer)
