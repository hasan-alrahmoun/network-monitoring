"""P3 use cases on disposable migrated DELETE SQLite and real P1 hashing."""
import asyncio
import hashlib
import json
from pathlib import Path
from unittest.mock import Mock

from alembic import command
from alembic.config import Config
import pytest
from sqlalchemy import event, select

from network_monitoring.application.auth import Authentication
from network_monitoring.application.auth_ports import AuthFailure
from network_monitoring.domain.permissions import Capability as C, Principal, permits, roles_for
from network_monitoring.infrastructure.auth.adapters import PasswordAdapter, StoreAdapter
from network_monitoring.infrastructure.auth.crypto import CryptoProofs, LOGIN_TTL_US, encode
from network_monitoring.infrastructure.persistence.database import create_sqlite_engine
from network_monitoring.infrastructure.persistence import models as m
from network_monitoring.infrastructure.persistence.sessions import ABSOLUTE_US, IDLE_US
from network_monitoring.infrastructure.security.passwords import Argon2Passwords
from network_monitoring.infrastructure.security.hash_executor import HashExecutor
from network_monitoring.application.login_admission import LoginAdmission

PASSWORD = 'test-only authentication password'
SECRET = bytes(range(32))


class Clock:
    now = 1_000_000
    def __call__(self):
        return self.now


@pytest.fixture(scope='module')
def passwords():
    return Argon2Passwords()


@pytest.fixture
def env(tmp_path, passwords):
    path = tmp_path/'p3.sqlite'
    cfg = Config(str(Path(__file__).resolve().parents[1]/'alembic.ini'))
    cfg.attributes['database_path'] = path
    command.upgrade(cfg, 'head')
    engine = create_sqlite_engine(path)
    encoded = passwords.hash(PASSWORD)
    with engine.begin() as c:
        c.execute(m.roles.insert(), [dict(id=1, name='Administrator'), dict(id=2, name='Viewer')])
        c.execute(m.users.insert(), [dict(id=1, username='admin', password_hash=encoded, role_id=1),
            dict(id=2, username='viewer', password_hash=encoded, role_id=2),
            dict(id=3, username='disabled', password_hash=encoded, role_id=2, enabled=False)])
        # Explicitly update because executemany uses the first parameter set's keys.
        c.execute(m.users.update().where(m.users.c.id==3).values(enabled=False))
    clock = Clock()
    executor = HashExecutor()
    service = Authentication(StoreAdapter(engine), PasswordAdapter(passwords, executor),
        LoginAdmission(SECRET, clock=lambda: clock.now/1_000_000), CryptoProofs(SECRET), clock=clock)
    try:
        yield service, engine, clock
        with engine.connect() as c:
            assert c.exec_driver_sql('PRAGMA integrity_check').scalar() == 'ok'
            assert c.exec_driver_sql('PRAGMA foreign_key_check').all() == []
            assert [c.exec_driver_sql('PRAGMA '+p).scalar() for p in
                    ['journal_mode','synchronous','foreign_keys','busy_timeout']] == ['delete',2,1,5000]
    finally:
        asyncio.run(executor.aclose())
        engine.dispose()


async def login(service, username='admin', password=PASSWORD, **kwargs):
    context = service.issue_login_context('127.0.0.1')
    return await service.login('127.0.0.1', [json.dumps(dict(username=username,password=password)).encode()],
                               login_cookie=context, login_proof=context, **kwargs)


def fails(code):
    return pytest.raises(AuthFailure, match='^'+code+'$')


@pytest.mark.parametrize('role,capability,expected', [
    (role,cap, role=='Administrator' or role=='Viewer' and cap not in {C.MANAGE_BUSINESS, C.MANAGE_USERS})
    for role in ['Administrator','Viewer','Unknown','administrator',''] for cap in C])
def test_explicit_domain_policy(role,capability,expected):
    assert permits(Principal(1,role),capability) is expected
    assert permits(Principal(0,role),capability) is expected
    assert not permits(Principal(1,role,False),capability)
    assert not permits(None,capability)
    assert not permits(Principal('invalid',role),capability)
    assert not permits(Principal(True,role),capability)
    assert not permits(Principal(1,role),capability.value)
    assert roles_for('invented') == frozenset()


def test_login_digest_only_and_repr_logs(env,caplog):
    service,engine,clock = env
    async def scenario():
        material = await login(service)
        assert len(material.token)==43 and len(material.csrf_proof)==43
        assert material.token not in repr(material)
        account = service.store.account('admin')
        assert account.password_hash not in repr(account)
        with engine.connect() as c:
            row = c.execute(select(m.auth_sessions)).mappings().one()
            assert row['token_digest']==service.proofs.digest(material.token)
            assert row['absolute_expires_at_us']==clock.now+ABSOLUTE_US
            assert material.token not in str(row) and PASSWORD not in str(row)
        assert await service.resolve(material.token)==Principal(1,'Administrator')
        assert material.csrf_proof==await service.issue_session_proof(material.token)
        assert material.token not in caplog.text and PASSWORD not in caplog.text
    asyncio.run(scenario())


@pytest.mark.parametrize('username,password',[('admin','wrong'),('unknown',PASSWORD),('disabled',PASSWORD)])
def test_generic_failure_parity(env,username,password):
    service,engine,_=env
    async def scenario():
        with fails('invalid_credentials') as exc:
            await login(service,username,password)
        assert username not in repr(exc.value) and password not in repr(exc.value)
        with engine.connect() as c: assert c.scalar(select(m.auth_sessions.c.token_digest)) is None
    asyncio.run(scenario())


@pytest.mark.parametrize('change',[dict(enabled=False),dict(password_hash='changed')])
def test_account_race_after_hash_before_insert(env,change):
    service,engine,_=env
    original=service.passwords
    class Racing:
        async def verify(self,*args,**kwargs):
            result=await original.verify(*args,**kwargs)
            with engine.begin() as c: c.execute(m.users.update().where(m.users.c.id==1).values(**change))
            return result
    service.passwords=Racing()
    async def scenario():
        with fails('invalid_credentials'): await login(service)
        with engine.connect() as c: assert c.scalar(select(m.auth_sessions.c.token_digest)) is None
    asyncio.run(scenario())


def test_independent_concurrent_login_and_existing_conflict(env):
    service,engine,_=env
    async def scenario():
        a,b=await asyncio.gather(login(service),login(service))
        assert a.token!=b.token
        assert await service.resolve(a.token)==await service.resolve(b.token)
        with fails('already_authenticated'): await login(service,existing_session=a.token)
        await service.logout(a.token,a.csrf_proof)
        with fails('unauthenticated'): await service.resolve(a.token)
        assert await service.resolve(b.token)==Principal(1,'Administrator')
        # Revoked old cookie does not prohibit a fresh login.
        c=await login(service,existing_session=a.token)
        assert c.token not in {a.token,b.token}
    asyncio.run(scenario())


@pytest.mark.parametrize('delta,expected', [(-1,'invalid_clock'),(0,None),(IDLE_US-1,None),
                                         (IDLE_US,'unauthenticated'),(ABSOLUTE_US,'unauthenticated')])
def test_exact_session_boundaries(env,delta,expected):
    service,_,clock=env
    async def scenario():
        a=await login(service)
        clock.now+=delta
        if expected:
            with fails(expected): await service.resolve(a.token)
        else: assert await service.resolve(a.token)==Principal(1,'Administrator')
    asyncio.run(scenario())


def test_absolute_expiry_current_role_and_denied_no_touch(env):
    service,engine,clock=env
    async def scenario():
        a=await login(service,'viewer')
        clock.now+=1
        with fails('access_denied'): await service.resolve(a.token,C.MANAGE_BUSINESS)
        assert service.store.sessions.lookup(service.proofs.digest(a.token)).last_seen_at_us==clock.now-1
        assert await service.resolve(a.token,C.READ_BUSINESS)==Principal(2,'Viewer')
        with engine.begin() as c: c.execute(m.users.update().where(m.users.c.id==2).values(role_id=1))
        assert await service.resolve(a.token,C.MANAGE_BUSINESS)==Principal(2,'Administrator')
        with engine.begin() as c:
            c.execute(m.auth_sessions.update().values(last_seen_at_us=1_000_000+ABSOLUTE_US-1))
        clock.now=1_000_000+ABSOLUTE_US-1
        assert await service.resolve(a.token)==Principal(2,'Administrator')
        clock.now+=1
        with fails('unauthenticated'): await service.resolve(a.token)
    asyncio.run(scenario())


def test_disable_and_logout_expired_disabled_retained_replay(env):
    service,engine,clock=env
    async def scenario():
        a=await login(service)
        original=service.store.sessions.lookup(service.proofs.digest(a.token))
        with engine.begin() as c: c.execute(m.users.update().where(m.users.c.id==1).values(enabled=False))
        with fails('unauthenticated'): await service.resolve(a.token)
        clock.now+=ABSOLUTE_US
        first,second=await asyncio.gather(service.logout(a.token,a.csrf_proof),service.logout(a.token,a.csrf_proof))
        assert sorted([first,second])==['already_revoked','revoked']
        revoked=service.store.sessions.lookup(service.proofs.digest(a.token))
        assert revoked.last_seen_at_us==original.last_seen_at_us
        clock.now+=1
        assert await service.logout(a.token,a.csrf_proof)=='already_revoked'
        assert service.store.sessions.lookup(service.proofs.digest(a.token)).revoked_at_us==revoked.revoked_at_us
        assert await service.cleanup()==1
        with fails('unauthenticated'): await service.logout(a.token,a.csrf_proof)
    asyncio.run(scenario())


def test_missing_and_cross_session_logout_proof_no_storage(env):
    service,engine,_=env
    async def scenario():
        a,b=await asyncio.gather(login(service),login(service))
        with fails('csrf_invalid'): await service.logout(a.token,b.csrf_proof)
        assert service.store.sessions.lookup(service.proofs.digest(a.token)).revoked_at_us is None
        unknown=service.proofs.new_session()
        with fails('csrf_invalid'): await service.logout(unknown.token,a.csrf_proof)
        with fails('unauthenticated'): await service.logout(unknown.token,unknown.csrf_proof)
        with fails('csrf_invalid'): await service.verify_session_proof(a.token,b.csrf_proof)
        assert await service.verify_session_proof(a.token,a.csrf_proof)==Principal(1,'Administrator')
    asyncio.run(scenario())


@pytest.mark.parametrize('value',[None,7,b'x','', 'a'*42,'a'*44,'a'*43+'=', 'a'*42+'!', '\u0131'*43])
def test_session_malformed_canonical(env,value):
    service,_,_=env
    async def scenario():
        with fails('invalid_session'): await service.resolve(value)
        with fails('invalid_session'): await service.logout(value,'invalid')
    asyncio.run(scenario())


def test_noncanonical_padding_bits():
    crypto=CryptoProofs(SECRET)
    token=encode(bytes(32))
    with fails('invalid_session'): crypto.digest(token[:-1]+'B')
    assert crypto.digest(token)==hashlib.sha256(bytes(32)).hexdigest()


@pytest.mark.parametrize('delta,valid',[(-1,False),(0,True),(LOGIN_TTL_US-1,True),(LOGIN_TTL_US,False)])
def test_login_csrf_expiry_and_backward(delta,valid):
    crypto=CryptoProofs(SECRET);start=1_000_000
    context=crypto.issue_login(start)
    assert crypto.verify_login(context,context,start+delta) is valid


@pytest.mark.parametrize('bad',[None,17,b'bad','', 'A'*95,'A'*97,'='*96,'!'*96,'\u0131'*96])
def test_login_csrf_malformed(bad):
    crypto=CryptoProofs(SECRET);context=crypto.issue_login(100)
    assert not crypto.verify_login(context,bad,100)
    assert not crypto.verify_login(bad,bad,100)


def test_csrf_tampering_domains_rotation_and_replay():
    crypto=CryptoProofs(SECRET);other=CryptoProofs(bytes(reversed(SECRET)))
    context=crypto.issue_login(100);different=crypto.issue_login(100)
    assert context!=different
    assert not crypto.verify_login(context,different,100)
    tampered=('A' if context[0]!='A' else 'B')+context[1:]
    assert not crypto.verify_login(tampered,tampered,100)
    assert not other.verify_login(context,context,100)
    a=crypto.new_session();b=crypto.new_session()
    assert a.csrf_proof!=b.csrf_proof
    assert not crypto.verify_session(a.token,b.csrf_proof)
    assert not crypto.verify_session(a.token,'!'*43)
    assert not other.verify_session(a.token,a.csrf_proof)
    assert other.digest(a.token)==crypto.digest(a.token)
    # Signed login context is deliberately reusable until expiry, not one-time storage.
    assert crypto.verify_login(context,context,101)
    assert crypto.verify_login(context,context,102)


def test_login_context_wrong_credentials_reuse_success_and_conflict(env):
    service,_,clock=env
    async def scenario():
        context=service.issue_login_context('127.0.0.1')
        args=dict(login_cookie=context,login_proof=context)
        with fails('invalid_credentials'):
            await service.login('127.0.0.1',[json.dumps(dict(username='admin',password='bad')).encode()],**args)
        a=await service.login('127.0.0.1',[json.dumps(dict(username='admin',password=PASSWORD)).encode()],**args)
        assert service.proofs.verify_login(context,context,clock.now)
        with fails('already_authenticated'):
            await service.login('127.0.0.1',[json.dumps(dict(username='admin',password=PASSWORD)).encode()],existing_session=a.token,**args)
        # P4 clears login context on success. Without that cookie the context fails.
        with fails('csrf_invalid'):
            await service.login('127.0.0.1',[],login_cookie=None,login_proof=context)
    asyncio.run(scenario())


def test_admission_before_hash_invalid_body_and_context_independence(env):
    service,_,_=env
    async def scenario():
        context=service.issue_login_context('127.0.0.1')
        for _ in range(5):
            with fails('invalid_credentials'): await login(service,'admin','bad')
        verifier=Mock()
        service.passwords=verifier
        with fails('rate_limited'): await login(service,'admin','bad')
        verifier.verify.assert_not_called()
        for _ in range(15):
            with fails('invalid_credential_json'):
                await service.login('127.0.0.1',[b'bad'],login_cookie=context,login_proof=context)
        with fails('rate_limited'):
            await service.login('127.0.0.1',[b'bad'],login_cookie=context,login_proof=context)
        assert service.issue_login_context('127.0.0.1')
    asyncio.run(scenario())


def test_cap_cleanup_and_atomic_failure(env):
    service,engine,clock=env
    with engine.begin() as c:
        c.execute(m.auth_sessions.insert(),[dict(token_digest=f'{i:064x}',user_id=1,
            created_at_us=clock.now,last_seen_at_us=clock.now,absolute_expires_at_us=clock.now+ABSOLUTE_US) for i in range(10000)])
    async def scenario():
        with fails('session_capacity_unavailable'): await login(service)
        with engine.begin() as c:
            c.execute(m.auth_sessions.update().where(m.auth_sessions.c.token_digest==f'{0:064x}').values(revoked_at_us=clock.now))
        assert await login(service)
        assert service.store.sessions.lookup(f'{0:064x}') is None
    asyncio.run(scenario())


@pytest.mark.parametrize('operation',['login','resolve','logout'])
def test_commit_failure_no_success_or_partial_mutation(env,operation):
    service,engine,clock=env
    async def scenario():
        a=await login(service)
        original=engine.dialect.do_commit
        # Fail only writes so the login account-read transaction still completes.
        def fail_on_write(connection):
            if connection.total_changes:
                import sqlite3
                raise sqlite3.OperationalError('private driver input')
            original(connection)
        engine.dialect.do_commit=fail_on_write
        clock.now+=1
        try:
            with fails('storage_unavailable'):
                if operation=='login': await login(service)
                elif operation=='resolve': await service.resolve(a.token)
                else: await service.logout(a.token,a.csrf_proof)
        finally: engine.dialect.do_commit=original
        with engine.connect() as c: assert len(c.execute(select(m.auth_sessions)).all())==1
        record=service.store.sessions.lookup(service.proofs.digest(a.token))
        assert record.revoked_at_us is None and record.last_seen_at_us==clock.now-1
    asyncio.run(scenario())


def test_real_writer_contention_no_retries_recovers(env):
    service,engine,_=env
    async def scenario():
        a=await login(service)
        def immediate(dbapi,record): dbapi.execute('PRAGMA busy_timeout=0')
        event.listen(engine,'connect',immediate)
        try:
            with engine.connect() as holder:
                holder.execute(m.users.update().where(m.users.c.id==1).values(password_hash='held'))
                with fails('storage_unavailable'): await service.resolve(a.token)
                with fails('storage_unavailable'): await service.logout(a.token,a.csrf_proof)
                holder.rollback()
        finally: event.remove(engine,'connect',immediate)
        assert await service.resolve(a.token)==Principal(1,'Administrator')
    asyncio.run(scenario())


def test_framework_independent_imports():
    import ast
    root=Path(__file__).resolve().parents[1]/'src/network_monitoring'
    for name in ['domain/permissions.py','application/auth.py','application/auth_ports.py']:
        tree=ast.parse((root/name).read_text(encoding='utf-8-sig'))
        for node in ast.walk(tree):
            names=([node.module or ''] if isinstance(node,ast.ImportFrom) else
                   [a.name for a in node.names] if isinstance(node,ast.Import) else [])
            assert all('fastapi' not in n and 'sqlalchemy' not in n and '.infrastructure' not in n for n in names)


@pytest.mark.parametrize('now',[-1,True,1.5,2**63])
def test_invalid_clocks(env,now):
    service,_,clock=env
    clock.now=now
    with fails('invalid_clock'): service.issue_login_context('127.0.0.1')


def test_secret_rotation_allows_new_proof_not_old_logout(env):
    service,_,_=env
    async def scenario():
        a=await login(service)
        service.proofs=CryptoProofs(bytes(reversed(SECRET)))
        with fails('csrf_invalid'): await service.logout(a.token,a.csrf_proof)
        # Rotation invalidates CSRF, not the session token or persisted digest.
        assert await service.resolve(a.token)==Principal(1,'Administrator')
        fresh=await service.issue_session_proof(a.token)
        assert fresh!=a.csrf_proof
        assert await service.logout(a.token,fresh)=='revoked'
    asyncio.run(scenario())


def test_context_budget_does_not_consume_credentials(env):
    service,_,_=env
    async def scenario():
        context=service.issue_login_context('127.0.0.1')
        for _ in range(29): service.issue_login_context('127.0.0.1')
        with fails('rate_limited'): service.issue_login_context('127.0.0.1')
        material=await service.login('127.0.0.1',[json.dumps(dict(username='admin',password=PASSWORD)).encode()],
                                     login_cookie=context,login_proof=context)
        assert material.token
    asyncio.run(scenario())


def test_bounded_hash_capacity_consumes_attempt_and_cancellation_retains_slot(env):
    from threading import Event
    service,engine,_=env
    executor=service.passwords.executor
    async def scenario():
        release=Event();started=[Event(),Event()]
        def block(i):
            started[i].set()
            if not release.wait(5): raise RuntimeError('test deadline')
        jobs=[asyncio.create_task(executor.run(block,i)) for i in range(2)]
        try:
            for marker in started: assert await asyncio.to_thread(marker.wait,3)
            jobs[0].cancel()
            with pytest.raises(asyncio.CancelledError): await jobs[0]
            with fails('hash_capacity_unavailable') as exc: await login(service)
            assert exc.value.retry_after==1
            with engine.connect() as c: assert c.scalar(select(m.auth_sessions.c.token_digest)) is None
            # Failed capacity reservation still counts among five username slots.
            for _ in range(4): assert service.admission.credentials('127.0.0.1','admin').allowed
            assert not service.admission.credentials('127.0.0.1','admin').allowed
        finally:
            release.set()
            await jobs[1]
    asyncio.run(scenario())


def test_hash_worker_failures_are_secret_safe(env):
    service,_,_=env
    class Broken:
        def verify(self,*args,**kwargs): raise RuntimeError(PASSWORD)
    service.passwords.passwords=Broken()
    async def scenario():
        with fails('hash_unavailable') as exc: await login(service)
        assert PASSWORD not in str(exc.value)
    asyncio.run(scenario())


def test_unknown_capabilities_and_disabled_principals_deny_without_touch(env):
    service,_,clock=env
    async def scenario():
        a=await login(service)
        clock.now+=1
        with fails('access_denied'): await service.resolve(a.token,'future_admin_capability')
        with fails('access_denied'): service.authorize(Principal(1,'Unknown'),C.READ_BUSINESS)
        with fails('access_denied'): service.authorize(Principal(1,'Administrator',False),C.READ_BUSINESS)
        with fails('access_denied'): service.authorize(None,C.READ_BUSINESS)
        assert service.store.sessions.lookup(service.proofs.digest(a.token)).last_seen_at_us==clock.now-1
    asyncio.run(scenario())


@pytest.mark.parametrize('chunks,content_type,code',[([b'{}'],'text/plain','unsupported_content_type'),
    ([b'x'*4097],'application/json','credential_body_too_large'),
    ([b'{}'],'application/json','invalid_credential_fields')])
def test_input_failure_codes_preserved_for_future_p4(env,chunks,content_type,code):
    service,_,_=env
    async def scenario():
        context=service.issue_login_context('127.0.0.1')
        with fails(code):
            await service.login('127.0.0.1',chunks,login_cookie=context,login_proof=context,content_type=content_type)
    asyncio.run(scenario())
