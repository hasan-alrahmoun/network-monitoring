"""T09 HTTP and atomicity checks on disposable migrated DELETE/FULL files."""
import asyncio
from collections import deque
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import sqlite3
from threading import Event
from types import SimpleNamespace

import pytest
from sqlalchemy import event, func, select

from network_monitoring.application.auth_ports import AuthFailure
from network_monitoring.application.users import parse_user_input
from network_monitoring.domain.permissions import Capability, Principal, roles_for
from network_monitoring.infrastructure.persistence import models as m
from network_monitoring.infrastructure.persistence.database import create_sqlite_engine
from network_monitoring.infrastructure.security.hash_executor import HashCapacityError
from network_monitoring.infrastructure.security.passwords import PasswordServiceError, supported_hash
from test_http_auth import setup_http, login, PASSWORD

NEW_PASSWORD = 'T09 test-only new password'


@pytest.fixture
def env(setup_http):
    client, app, rt, clock = setup_http()
    response = login(client)
    assert response.status_code == 200
    token = client.cookies.get(rt.settings.session_cookie_name)
    actor = rt.users.actor(Principal(1, 'Administrator'), token)
    def request(method, path, data=None, **kwargs):
        headers = {'Origin': rt.settings.external_origin, 'X-CSRF-Token': response.json()['csrf_token']}
        headers.update(kwargs.pop('headers', {}))
        return client.request(method, path, json=data, headers=headers, **kwargs)
    return SimpleNamespace(client=client, app=app, rt=rt, clock=clock, request=request,
                           actor=actor, token=token, proof=response.json()['csrf_token'])


def fingerprint(env):
    # Assertions compare a whole-fixture fingerprint, never credential-bearing rows.
    with env.rt.engine.connect() as c:
        rows = [list(map(tuple, c.execute(select(table).order_by(*table.primary_key.columns)).all()))
                for table in (m.users, m.auth_sessions)]
    return hashlib.sha256(json.dumps(rows).encode()).hexdigest()


def session(env, user_id):
    value = env.rt.auth.proofs.new_session()
    with env.rt.engine.connect() as c:
        encoded = c.scalar(select(m.users.c.password_hash).where(m.users.c.id == user_id))
    assert env.rt.auth.store.insert(env.rt.auth.proofs.digest(value.token), user_id, encoded, env.clock.now)
    return value


def add_administrator(env):
    with env.rt.engine.begin() as c:
        encoded = c.scalar(select(m.users.c.password_hash).where(m.users.c.id == 1))
        c.execute(m.users.insert().values(id=4, username='second-admin', role_id=1, password_hash=encoded))
    value = session(env, 4)
    return env.rt.users.actor(Principal(4, 'Administrator'), value.token)


def assert_no_private_response(env, response):
    with env.rt.engine.connect() as c:
        encoded = c.scalar(select(m.users.c.password_hash).where(m.users.c.id == 1))
    assert all(v not in response.text for v in (PASSWORD, NEW_PASSWORD, encoded, env.token, env.proof))
    assert response.headers['cache-control'] == 'no-store'


def test_administrator_list_create_case_sensitive_and_new_login(env):
    assert roles_for(Capability.MANAGE_USERS) == frozenset({'Administrator'})
    result = env.client.get('/users?limit=2')
    assert result.status_code == 200
    assert_no_private_response(env, result)
    assert result.json() == {'users': [
        {'id': 1, 'username': 'admin', 'role': 'Administrator', 'enabled': True},
        {'id': 2, 'username': 'viewer', 'role': 'Viewer', 'enabled': True}], 'next_after_id': 2}
    assert env.client.get('/users?limit=2&after_id=2').json()['users'] == [
        {'id': 3, 'username': 'disabled', 'role': 'Viewer', 'enabled': False}]
    for name, role in [('NewUser', 'Viewer'), ('newuser', 'Administrator')]:
        result = env.request('POST', '/users', {'username': name, 'password': NEW_PASSWORD, 'role': role})
        assert result.status_code == 201
        assert set(result.json()) == {'id', 'username', 'role', 'enabled'}
        assert result.json()['role'] == role and result.json()['enabled'] is True
        with env.rt.engine.connect() as c:
            encoded=c.scalar(select(m.users.c.password_hash).where(m.users.c.id==result.json()['id']))
        assert supported_hash(encoded)
        assert_no_private_response(env, result)
    env.client.cookies.clear()
    assert login(env.client, 'NewUser', NEW_PASSWORD).status_code == 200
    assert env.client.get('/auth/me').json()['role'] == 'Viewer'
    env.client.cookies.clear()
    assert login(env.client, 'newuser', NEW_PASSWORD).status_code == 200
    assert env.client.get('/auth/me').json()['role'] == 'Administrator'


ENDPOINTS = [('GET', '/users', None), ('POST', '/users', {'username': 'extra', 'password': NEW_PASSWORD, 'role': 'Viewer'}),
    ('PATCH', '/users/2/role', {'role': 'Administrator'}), ('PATCH', '/users/2/disable', {}),
    ('POST', '/users/2/reset-password', {'password': NEW_PASSWORD})]


@pytest.mark.parametrize('method,path,data', ENDPOINTS)
@pytest.mark.parametrize('identity', ['anonymous', 'viewer'])
def test_anonymous_and_viewer_denied_all_routes(env, method, path, data, identity):
    env.client.cookies.clear()
    proof = 'absent-proof'
    if identity == 'viewer':
        proof = login(env.client, 'viewer').json()['csrf_token']
    before = fingerprint(env)
    result = env.request(method, path, data, headers={'X-CSRF-Token': proof})
    assert result.status_code == (401 if identity == 'anonymous' else 403)
    assert fingerprint(env) == before
    assert_no_private_response(env, result)


@pytest.mark.parametrize('method,path,data', ENDPOINTS[1:])
@pytest.mark.parametrize('violation', ['csrf', 'origin', 'host'])
def test_transport_rejection_precedes_mutation(env, method, path, data, violation):
    before = fingerprint(env)
    bad = {'csrf': {'X-CSRF-Token': 'wrong'}, 'origin': {'Origin': 'http://other.invalid'},
           'host': {'Host': 'other.invalid'}}[violation]
    result = env.request(method, path, data, headers=bad)
    assert result.status_code == (400 if violation == 'host' else 403)
    assert fingerprint(env) == before


@pytest.mark.parametrize('body', [b'{', b'[]', b'null', b'{}',
    b'{"username":"x","username":"y","password":"x","role":"Viewer"}',
    b'{"username":"x","password":"x","role":"Viewer","enabled":true}',
    b'{"username":1,"password":"a long test password","role":"Viewer"}',
    b'{"username":"x","password":true,"role":"Viewer"}',
    b'{"username":"x","password":"short","role":"Viewer"}',
    b'{"username":"x","password":"a long test password","role":null}',
    b'{"username":"x","password":"a long test password","role":"Owner"}',
    b'{"username":"x\\u0000","password":"a long test password","role":"Viewer"}',
    b'{"username":"x","password":"a long test password","role":NaN}', b'\xff'])
def test_strict_create_input_no_change(env, body):
    before = fingerprint(env)
    result = env.client.post('/users', content=body, headers={'Origin': env.rt.settings.external_origin,
        'X-CSRF-Token': env.proof, 'Content-Type': 'application/json'})
    assert result.status_code == 422 and result.json() == {'detail': 'invalid_request'}
    assert fingerprint(env) == before
    assert_no_private_response(env, result)


def test_body_bounds_duplicate_headers_and_chunk_parser(env):
    headers={'Origin': env.rt.settings.external_origin, 'X-CSRF-Token': env.proof, 'Content-Type': 'application/json'}
    before=fingerprint(env)
    assert env.client.post('/users', content=b' '*4097, headers=headers).status_code == 413
    assert env.client.post('/users', content=b'{}', headers=headers | {'Content-Type':'text/plain'}).status_code == 415
    pairs=list(headers.items())+[('Content-Type','application/json')]
    assert env.client.post('/users', content=b'{}', headers=pairs).status_code == 415
    for chunks in ([b'']*4097, [b'{"role":"Viewer","role":"Administrator"}'], [b'{"x":Infinity}']):
        with pytest.raises(AuthFailure):parse_user_input(chunks, {'role'})
    assert fingerprint(env) == before


@pytest.mark.parametrize('query', ['limit=0','limit=101','limit=-1','after_id=-1','after_id=true',
    'limit=1&limit=2','unknown=1','after_id=9223372036854775808','limit=01'])
def test_list_query_is_strict_and_bounded(env, query):
    assert env.client.get('/users?'+query).status_code == 422


@pytest.mark.parametrize('method,path,data', [
    ('PATCH','/users/2/role',{'role':'Owner'}), ('PATCH','/users/2/role',{'role':True}),
    ('PATCH','/users/2/disable',{'enabled':True}), ('POST','/users/2/reset-password',{'password':'short'}),
    ('PATCH','/users/0/disable',{}), ('PATCH','/users/01/disable',{}),
    ('PATCH','/users/9223372036854775808/disable',{})])
def test_mutation_validation(env, method, path, data):
    before=fingerprint(env)
    assert env.request(method,path,data).status_code == 422
    assert fingerprint(env) == before


def test_duplicates_and_missing_account_are_safe(env):
    before=fingerprint(env)
    assert env.request('POST','/users',{'username':'admin','password':NEW_PASSWORD,'role':'Viewer'}).status_code == 409
    for path,data in [('/users/999/role',{'role':'Viewer'}),('/users/999/disable',{})]:
        assert env.request('PATCH',path,data).status_code == 404
    result=env.request('POST','/users/999/reset-password',{'password':NEW_PASSWORD})
    assert result.status_code == 404 and result.json() == {'detail':'not_found'}
    assert_no_private_response(env,result)
    assert fingerprint(env) == before


@pytest.mark.parametrize('operation', ['role','disable','reset-password'])
def test_target_sessions_revoked_atomically_and_history_retained(env, operation):
    target=session(env,2)
    additional=session(env,2)
    terminal=session(env,2)
    terminal_digest=env.rt.auth.proofs.digest(terminal.token)
    env.rt.auth.store.revoke(terminal_digest,env.clock.now)
    terminal_before=env.rt.auth.store.sessions.lookup(terminal_digest)
    digest=env.rt.auth.proofs.digest(target.token)
    old=env.rt.auth.store.sessions.lookup(digest)
    env.clock.now += 1
    method='POST' if operation=='reset-password' else 'PATCH'
    values={'role':'Administrator'} if operation=='role' else ({'password':NEW_PASSWORD} if operation=='reset-password' else {})
    result=env.request(method,'/users/2/'+operation,values)
    assert result.status_code == 200
    assert_no_private_response(env,result)
    after=env.rt.auth.store.sessions.lookup(digest)
    assert after.revoked_at_us == env.clock.now
    assert env.rt.auth.store.sessions.lookup(env.rt.auth.proofs.digest(additional.token)).revoked_at_us == env.clock.now
    assert env.rt.auth.store.sessions.lookup(terminal_digest) == terminal_before
    assert (old.user_id,old.created_at_us,old.last_seen_at_us,old.absolute_expires_at_us) == (
        after.user_id,after.created_at_us,after.last_seen_at_us,after.absolute_expires_at_us)
    result=env.client.get('/auth/me',headers={'Cookie':'nm_session='+target.token})
    assert result.status_code == 401
    env.client.cookies.clear()
    if operation=='reset-password':
        assert login(env.client,'viewer',PASSWORD).status_code == 401
        assert login(env.client,'viewer',NEW_PASSWORD).status_code == 200
    elif operation=='disable':
        assert login(env.client,'viewer',PASSWORD).status_code == 401
    else:
        assert login(env.client,'viewer',PASSWORD).status_code == 200
        assert env.client.get('/auth/me').json()['role'] == 'Administrator'


def test_repeated_disable_and_same_role_are_deterministic(env):
    target=session(env,2)
    before=fingerprint(env)
    assert env.request('PATCH','/users/2/role',{'role':'Viewer'}).status_code == 200
    assert fingerprint(env) == before
    assert env.request('PATCH','/users/2/disable',{}).status_code == 200
    env.clock.now += 1
    # Session touch only advances the requester's activity, so compare terminal target row.
    row=env.rt.auth.store.sessions.lookup(env.rt.auth.proofs.digest(target.token))
    assert env.request('PATCH','/users/2/disable',{}).status_code == 200
    assert env.rt.auth.store.sessions.lookup(env.rt.auth.proofs.digest(target.token)) == row


@pytest.mark.parametrize('operation', ['role','disable'])
def test_last_enabled_administrator_cannot_be_removed(env, operation):
    # A disabled Administrator must not count toward the safety check.
    with env.rt.engine.begin() as c:
        c.execute(m.users.update().where(m.users.c.id==3).values(role_id=1))
    before=fingerprint(env)
    result=env.request('PATCH','/users/1/'+operation,{'role':'Viewer'} if operation=='role' else {})
    assert result.status_code == 409 and result.json() == {'detail':'conflict'}
    assert fingerprint(env) == before


@pytest.mark.parametrize('operation', ['role','disable','reset-password'])
def test_self_mutations_are_safe_with_another_administrator(env, operation):
    if operation!='reset-password':add_administrator(env)
    result=env.request('POST' if operation=='reset-password' else 'PATCH','/users/1/'+operation,
        {'role':'Viewer'} if operation=='role' else ({'password':NEW_PASSWORD} if operation=='reset-password' else {}))
    assert result.status_code == 200
    assert env.client.get('/auth/me').status_code == 401


@pytest.mark.parametrize('failure', ['hash','hash_capacity','db_statement','db_commit'])
@pytest.mark.parametrize('operation', ['create','reset'])
def test_failures_are_generic_and_atomic(env, monkeypatch, caplog, failure, operation):
    before=fingerprint(env)
    original_execute=env.rt.engine.dialect.do_execute
    original_commit=env.rt.engine.dialect.do_commit
    touched=[False]
    def failed_hash(_):raise PasswordServiceError('password_service_unavailable')
    async def capacity(*args,**kwargs):raise HashCapacityError('hash_capacity_unavailable')
    if failure=='hash':monkeypatch.setattr(env.rt.auth.passwords.passwords,'hash',failed_hash)
    if failure=='hash_capacity':monkeypatch.setattr(env.rt.executor,'run',capacity)
    def execute(cursor,statement,parameters,context=None):
        mutation=statement.startswith(('UPDATE users ','INSERT INTO users '))
        if mutation:
            touched[0]=True
            if failure=='db_statement':raise sqlite3.OperationalError('test-only storage failure')
        return original_execute(cursor,statement,parameters,context)
    def commit(connection):
        if touched[0] and failure=='db_commit':raise sqlite3.OperationalError('test-only commit failure')
        return original_commit(connection)
    monkeypatch.setattr(env.rt.engine.dialect,'do_execute',execute)
    monkeypatch.setattr(env.rt.engine.dialect,'do_commit',commit)
    path='/users' if operation=='create' else '/users/2/reset-password'
    data={'username':'extra','password':NEW_PASSWORD,'role':'Viewer'} if operation=='create' else {'password':NEW_PASSWORD}
    result=env.request('POST',path,data)
    assert result.status_code == 503 and result.json() == {'detail':'service_unavailable'}
    assert fingerprint(env) == before
    assert_no_private_response(env,result)
    assert NEW_PASSWORD not in caplog.text and PASSWORD not in caplog.text
    assert env.rt.engine._writer_admission.snapshot()['owner'] == 0


@pytest.mark.parametrize('boundary', ['created','last_seen','invalid_clock'])
@pytest.mark.parametrize('operation', ['role','disable','reset'])
def test_revocation_clock_failure_rolls_back_everything(env, boundary, operation):
    target=session(env,2)
    digest=env.rt.auth.proofs.digest(target.token)
    if boundary=='invalid_clock':
        clock=lambda: True
    else:
        clock=lambda: env.clock.now
        with env.rt.engine.begin() as c:
            # Future-created sessions must be inserted, not modify immutable fields.
            if boundary=='created':
                future=env.rt.auth.proofs.new_session()
                c.execute(m.auth_sessions.insert().values(token_digest=env.rt.auth.proofs.digest(future.token),user_id=2,
                    created_at_us=env.clock.now+1,last_seen_at_us=env.clock.now+1,absolute_expires_at_us=env.clock.now+1+43_200_000_000))
            else:
                c.execute(m.auth_sessions.update().where(m.auth_sessions.c.token_digest==digest).values(last_seen_at_us=env.clock.now+1))
    before=fingerprint(env)
    repo=env.rt.users.store
    with pytest.raises(AuthFailure,match='^invalid_clock$'):
        if operation=='role':repo.change_role(env.actor,clock,2,'Administrator')
        elif operation=='disable':repo.disable(env.actor,clock,2)
        else:repo.reset_password(env.actor,clock,2,'test-only replacement, never committed')
    assert fingerprint(env) == before


def observed_queue(gate):
    queued=Event()
    class Observed(deque):
        def append(self,ticket):
            super().append(ticket)
            queued.set()
    gate._queue=Observed(gate._queue)
    return queued


@pytest.mark.parametrize('operation', ['role','disable'])
def test_concurrent_last_administrator_mutations_cannot_both_succeed(env, operation):
    second=add_administrator(env)
    gate=env.rt.engine._writer_admission
    held=gate.acquire()
    queued=observed_queue(gate)
    def mutate(actor):
        try:
            repo=env.rt.users.store
            if operation=='role':repo.change_role(actor,env.rt.auth._now,actor.user_id,'Viewer')
            else:repo.disable(actor,env.rt.auth._now,actor.user_id)
            return 'ok'
        except AuthFailure as error:return error.code
    with ThreadPoolExecutor(max_workers=2) as pool:
        try:
            first=pool.submit(mutate,env.actor)
            assert queued.wait(3)
            queued.clear()
            other=pool.submit(mutate,second)
            assert queued.wait(3)
        finally:gate.release(held)
        assert first.result(timeout=6)=='ok'
        assert other.result(timeout=6)=='last_administrator'
    with env.rt.engine.connect() as c:
        assert c.scalar(select(func.count()).select_from(m.users.join(m.roles)).where(
            m.users.c.enabled==True,m.roles.c.name=='Administrator')) == 1


@pytest.mark.parametrize('change', ['demote','disable','revoke'])
@pytest.mark.parametrize('operation', ['create','role','disable','reset'])
def test_requester_revalidated_after_waiting_for_writer(env, change, operation):
    add_administrator(env)
    gate=env.rt.engine._writer_admission
    held=gate.acquire()
    queued=observed_queue(gate)
    repo=env.rt.users.store
    operations={'create':lambda:repo.create(env.actor,env.rt.auth._now,'extra','test-only encoded','Viewer'),
        'role':lambda:repo.change_role(env.actor,env.rt.auth._now,2,'Administrator'),
        'disable':lambda:repo.disable(env.actor,env.rt.auth._now,2),
        'reset':lambda:repo.reset_password(env.actor,env.rt.auth._now,2,'test-only replacement')}
    # Another engine is an independent SQLite writer, unaffected by this gate.
    external=create_sqlite_engine(env.rt.engine.url.database,require_existing=True)
    with ThreadPoolExecutor(max_workers=1) as pool:
        try:
            pending=pool.submit(operations[operation])
            assert queued.wait(3)
            with external.connect().execution_options(sqlite_begin_immediate=True) as c:
                with c.begin():
                    if change=='demote':c.execute(m.users.update().where(m.users.c.id==1).values(role_id=2))
                    elif change=='disable':c.execute(m.users.update().where(m.users.c.id==1).values(enabled=False))
                    else:c.execute(m.auth_sessions.update().where(m.auth_sessions.c.token_digest==env.actor.session_digest).values(revoked_at_us=env.clock.now))
            before=fingerprint(env)
        finally:
            gate.release(held)
            external.dispose()
        with pytest.raises(AuthFailure,match='^access_denied$'):pending.result(timeout=6)
    assert fingerprint(env) == before


def test_hashing_is_outside_write_transaction_and_requester_is_rechecked(env, monkeypatch):
    second=add_administrator(env)
    started,release=Event(),Event()
    hash_password=env.rt.auth.passwords.passwords.hash
    def held_hash(password):
        assert env.rt.engine._writer_admission.snapshot()['owner']==0
        started.set()
        assert release.wait(6)
        return hash_password(password)
    monkeypatch.setattr(env.rt.auth.passwords.passwords,'hash',held_hash)
    async def scenario():
        pending=asyncio.create_task(env.rt.users.create(env.actor,'extra',NEW_PASSWORD,'Viewer'))
        try:
            assert await asyncio.to_thread(started.wait,3)
            await env.rt.users.change_role(second,1,'Viewer')
        finally:release.set()
        with pytest.raises(AuthFailure,match='^access_denied$'):await pending
    asyncio.run(scenario())
    with env.rt.engine.connect() as c:
        assert c.scalar(select(m.users.c.id).where(m.users.c.username=='extra')) is None


@pytest.mark.parametrize('operation', ['role','disable','reset-password'])
def test_revocation_storage_failure_rolls_back_account_and_sessions(env, monkeypatch, operation):
    session(env,2)
    before=fingerprint(env)
    original=env.rt.engine.dialect.do_execute
    def fail_revocation(cursor,statement,parameters,context=None):
        if statement.startswith('UPDATE auth_sessions SET revoked_at_us='):
            raise sqlite3.OperationalError('test-only revocation failure')
        return original(cursor,statement,parameters,context)
    monkeypatch.setattr(env.rt.engine.dialect,'do_execute',fail_revocation)
    result=env.request('POST' if operation=='reset-password' else 'PATCH','/users/2/'+operation,
        {'role':'Administrator'} if operation=='role' else ({'password':NEW_PASSWORD} if operation=='reset-password' else {}))
    assert result.status_code==503 and result.json()=={'detail':'service_unavailable'}
    assert fingerprint(env)==before


def test_users_keep_existing_deployed_proxy_boundary(setup_http):
    # Injected ASGI proxy evidence only; this is not TLS/browser acceptance.
    client,app,rt,clock=setup_http('deployed')
    proof=login(client).json()['csrf_token']
    assert client.get('/users').status_code==200
    result=client.post('/users',json={'username':'extra','password':NEW_PASSWORD,'role':'Viewer'},
        headers={'Origin':rt.settings.external_origin,'X-CSRF-Token':proof})
    assert result.status_code==201 and result.headers['cache-control']=='no-store'
    assert client.get('/users',headers={'X-Forwarded-Host':'other.invalid'}).status_code==400


@pytest.mark.parametrize('which,expected', [('bytes',413),('chunks',422),('deadline',408)])
def test_users_streaming_limits_and_deadline_precede_mutation(env, monkeypatch, which, expected):
    import network_monitoring.presentation.auth as transport
    monkeypatch.setattr(transport,'CREDENTIAL_RECEIVE_TIMEOUT_S',0.01)
    before=fingerprint(env)
    async def scenario():
        scope={'type':'http','asgi':{'version':'3.0'},'http_version':'1.1','method':'POST',
            'scheme':'http','path':'/users','raw_path':b'/users','root_path':'','query_string':b'',
            'client':('127.0.0.1',45000),'server':('127.0.0.1',8000),
            'headers':[(b'host',env.rt.settings.allowed_host.encode()),(b'origin',env.rt.settings.external_origin.encode()),
                (b'content-type',b'application/json'),(b'x-csrf-token',env.proof.encode()),(b'cookie',('nm_session='+env.token).encode())]}
        messages=iter([{'type':'http.request','body':b' '*4097,'more_body':False}] if which=='bytes' else
            ([{'type':'http.request','body':b'','more_body':True}]*4097 if which=='chunks' else [{'type':'http.request','body':b'{}','more_body':False}]))
        blocked=asyncio.Event()
        async def receive():
            if which=='deadline':await blocked.wait()
            return next(messages)
        sent=[]
        async def send(message):sent.append(message)
        await env.app(scope,receive,send)
        assert next(m['status'] for m in sent if m['type']=='http.response.start')==expected
    env.client.portal.call(scenario)
    assert fingerprint(env)==before
