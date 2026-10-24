"""P3 application contracts. Secret-bearing values suppress repr."""
from dataclasses import dataclass
from typing import Callable, Protocol
from network_monitoring.domain.permissions import Principal


class AuthFailure(RuntimeError):
    """Fixed application code; adapters must not expose driver/native details."""
    def __init__(self, code, retry_after=0):
        super().__init__(code)
        self.code = code
        self.retry_after = retry_after


@dataclass(frozen=True, repr=False)
class Account:
    user_id: int
    password_hash: str
    enabled: bool


@dataclass(frozen=True)
class Resolution:
    principal: Principal | None = None
    failure: str = 'unauthenticated'


@dataclass(frozen=True, repr=False)
class SessionMaterial:
    token: str
    csrf_proof: str


class AuthStore(Protocol):
    def account(self, username: str) -> Account | None: ...
    def insert(self, digest: str, user_id: int, expected_hash: str, now: int) -> bool: ...
    # A live clock is evaluated exactly once after the writer reservation;
    # an integer is an explicit deterministic evaluation time.
    def resolve(self, digest: str, now: int | Callable[[], int], allowed_roles: frozenset[str]) -> Resolution: ...
    def revoke(self, digest: str, now: int) -> str: ...
    def cleanup(self, now: int, *, batches: int = 10) -> int: ...


class PasswordVerifier(Protocol):
    async def verify(self, password: str, encoded: str | None, *, enabled: bool) -> bool: ...
    async def hash(self, password: str) -> str: ...


class AdmissionPort(Protocol):
    def credentials(self, peer: str, username: str | None = None): ...
    def context(self, peer: str): ...


class Proofs(Protocol):
    def new_session(self) -> SessionMaterial: ...
    def digest(self, token: str) -> str: ...
    def issue_login(self, now: int) -> str: ...
    def verify_login(self, cookie: str, proof: str, now: int) -> bool: ...
    def session_proof(self, token: str) -> str: ...
    def verify_session(self, token: str, proof: str) -> bool: ...
