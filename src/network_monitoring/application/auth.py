"""Authentication use cases; no HTTP types, cookies, ORM, retries or caches."""
import asyncio
from time import time_ns

from network_monitoring.domain.permissions import Capability, permits, roles_for
from .auth_ports import AuthFailure, AuthStore, PasswordVerifier, AdmissionPort, Proofs
from .security import CredentialInputError, parse_credentials


class Authentication:
    def __init__(self, store: AuthStore, passwords: PasswordVerifier,
                 admission: AdmissionPort, proofs: Proofs, *, clock=lambda: time_ns() // 1000,
                 db_work=asyncio.to_thread):
        self.store = store
        self.passwords = passwords
        self.admission = admission
        self.proofs = proofs
        self.clock = clock
        # P4 always injects its lifespan-owned bounded DB scheduler. The default
        # preserves standalone P3 composition; authentication policy is unchanged.
        self._db_work = db_work

    def _now(self):
        now = self.clock()
        if type(now) is not int or not 0 <= now <= 2**63-1:
            raise AuthFailure('invalid_clock')
        return now

    @staticmethod
    def _admit(result):
        if not result.allowed:
            raise AuthFailure(result.code, result.retry_after)

    def issue_login_context(self, peer):
        # P4 supplies a verified actual peer and bounds request receive time.
        self._admit(self.admission.context(peer))
        return self.proofs.issue_login(self._now())

    async def login(self, peer, chunks, *, login_cookie, login_proof,
                    existing_session=None, content_type='application/json'):
        now = self._now()
        if not self.proofs.verify_login(login_cookie, login_proof, now):
            raise AuthFailure('csrf_invalid')
        try:
            credentials = parse_credentials(chunks, content_type=content_type)
        except CredentialInputError as exc:
            self._admit(self.admission.credentials(peer, None))
            raise AuthFailure(str(exc)) from None
        self._admit(self.admission.credentials(peer, credentials.username))
        if existing_session is not None:
            try:
                principal = await self.resolve(existing_session)
            except AuthFailure as exc:
                if exc.code not in {'invalid_session', 'unauthenticated'}:
                    raise
            else:
                if principal is not None:
                    raise AuthFailure('already_authenticated')
        account = await self._db_work(self.store.account, credentials.username)
        matched = await self.passwords.verify(credentials.password,
            account.password_hash if account else None, enabled=account.enabled if account else False)
        if not matched or account is None:
            raise AuthFailure('invalid_credentials')
        # Validate expiry arithmetic before native storage binding. No material leaves
        # this call before the P2 insert has successfully committed.
        if now > 2**63-1 - 43_200_000_000:
            raise AuthFailure('invalid_clock')
        material = self.proofs.new_session()
        inserted = await self._db_work(self.store.insert, self.proofs.digest(material.token),
            account.user_id, account.password_hash, now)
        if not inserted:
            raise AuthFailure('invalid_credentials')
        return material

    async def resolve(self, token, capability=Capability.MANAGE_OWN_SESSION, *, now=None):
        digest = self.proofs.digest(token)
        allowed = roles_for(capability)
        if not allowed:
            raise AuthFailure('access_denied')
        # Live resolution samples once under the store's writer reservation.
        # Explicit timestamps remain deterministic fixed-time test inputs.
        if now is not None and (type(now) is not int or not 0 <= now <= 2**63-1):
            raise AuthFailure('invalid_clock')
        evaluation_time = self._now if now is None else now
        result = await self._db_work(self.store.resolve, digest, evaluation_time, allowed)
        if result.principal is None:
            raise AuthFailure(result.failure)
        self.authorize(result.principal, capability)
        return result.principal

    @staticmethod
    def authorize(principal, capability):
        # Usable by future business services too. Such mutations must recheck
        # current account/role within their own data transaction, not cache this.
        if not permits(principal, capability):
            raise AuthFailure('access_denied')
        return principal

    async def issue_session_proof(self, token):
        await self.resolve(token)
        return self.proofs.session_proof(token)

    async def verify_session_proof(self, token, proof, capability=Capability.MANAGE_OWN_SESSION):
        if not self.proofs.verify_session(token, proof):
            raise AuthFailure('csrf_invalid')
        return await self.resolve(token, capability)

    async def logout(self, token, proof):
        # Cryptographic syntax/CSRF precedes storage; P4 must check Host/Origin
        # first. Never resolve a principal or touch activity in this use case.
        digest = self.proofs.digest(token)
        if not self.proofs.verify_session(token, proof):
            raise AuthFailure('csrf_invalid')
        result = await self._db_work(self.store.revoke, digest, self._now())
        if result == 'missing':
            raise AuthFailure('unauthenticated')
        if result == 'clock_invalid':
            raise AuthFailure('invalid_clock')
        if result not in {'revoked', 'already_revoked'}:
            raise AuthFailure('storage_unavailable')
        return result

    async def cleanup(self, *, batches=10):
        # Explicit offline coordination primitive, never called by resolve/GET.
        return await self._db_work(self.store.cleanup, self._now(), batches=batches)
