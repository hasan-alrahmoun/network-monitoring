"""P4 HTTP contracts with real P1-P3 services and migrated disposable files."""
import asyncio
from contextlib import ExitStack
from dataclasses import replace
import json
from pathlib import Path
import re
from threading import Event

from alembic import command
from alembic.config import Config
from fastapi import Depends, Request
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import select

from network_monitoring.domain.permissions import Capability
from network_monitoring.infrastructure.persistence import models as m
from network_monitoring.infrastructure.persistence.database import create_sqlite_engine
from network_monitoring.infrastructure.security.config import SecuritySettings, SecurityConfigError
from network_monitoring.main import create_app, RAW_PEER_CONTRACT
from network_monitoring.presentation.auth import require_capability
from network_monitoring.presentation.security import login_cookie_name
from network_monitoring.serve import RawPeerConfig, build_config

SECRET = bytes(range(32))  # test-only fixture, never a production default
PASSWORD = 'P4 test-only password input'


class Clock:
    now = 1_000_000
    def __call__(self):
        return self.now


class BackendHTTP:
    """Injected-ASGI test proxy backend: external URL controls Secure cookie jar;
    actual backend scope is HTTP, as it is for Caddy -> loopback Uvicorn.
    This is not evidence of real TLS or browser behavior.
    """
    def __init__(self, app):
        self.app = app
    async def __call__(self, scope, receive, send):
        if scope['type'] == 'http':
            scope = dict(scope, scheme='http')
        await self.app(scope, receive, send)


@pytest.fixture
def setup_http(tmp_path):
    stack = ExitStack()
    counter = 0
    runtimes = []
    def setup(mode='local-development', *, peer='127.0.0.1', sentinels=False, docs=False):
        nonlocal counter
        counter += 1
        path = tmp_path/f'p4-{counter}.sqlite'
        cfg = Config(str(Path(__file__).resolve().parents[1]/'alembic.ini'))
        cfg.attributes['database_path'] = path
        command.upgrade(cfg, 'head')
        settings = SecuritySettings(mode, 'https://localhost:8443' if mode=='deployed' else 'http://127.0.0.1:8000',
                                    '127.0.0.1', ('127.0.0.1',) if mode=='deployed' else (), docs, SECRET)
        clock = Clock()
        app = create_app(settings=settings, database_path=path, clock=clock, transport_contract=RAW_PEER_CONTRACT)
        if sentinels:
            @app.get('/test/read')
            async def read(principal=Depends(require_capability(Capability.READ_BUSINESS))):
                return {'role':principal.role}
            @app.api_route('/test/manage', methods=['POST','PUT','PATCH','DELETE'])
            async def manage(principal=Depends(require_capability(Capability.MANAGE_BUSINESS))):
                return {'role':principal.role}
            @app.get('/test/context')
            async def context(request: Request, principal=Depends(require_capability(Capability.READ_BUSINESS))):
                context = request.state.security
                return {'peer':context.peer,'client':context.client,'original_peer':context.original_peer[0],
                        'scheme':request.scope['scheme'],'forwarded_visible':any(k.startswith(b'x-forwarded') for k,v in request.scope['headers'])}
        headers = {'x-forwarded-proto':'https','x-forwarded-host':'localhost:8443','x-forwarded-for':'192.0.2.50'} if mode=='deployed' else {}
        client = stack.enter_context(TestClient(BackendHTTP(app), base_url=settings.external_origin,
            client=(peer,45000), headers=headers, follow_redirects=False))
        rt = app.state.auth_runtime
        runtimes.append(rt)
        encoded = rt.auth.passwords.passwords.hash(PASSWORD)
        with rt.engine.begin() as c:
            c.execute(m.roles.insert(),[dict(id=1,name='Administrator'),dict(id=2,name='Viewer')])
            c.execute(m.users.insert(),[dict(id=1,username='admin',role_id=1,password_hash=encoded),
                dict(id=2,username='viewer',role_id=2,password_hash=encoded),
                dict(id=3,username='disabled',role_id=2,password_hash=encoded)])
            c.execute(m.users.update().where(m.users.c.id==3).values(enabled=False))
        return client, app, rt, clock
    yield setup
    try:
        for rt in runtimes:
            with rt.engine.connect() as c:
                assert c.exec_driver_sql('PRAGMA integrity_check').scalar() == 'ok'
                assert c.exec_driver_sql('PRAGMA foreign_key_check').all() == []
    finally:
        stack.close()
    assert all(rt.executor._closed and rt.executor._active == 0 for rt in runtimes)
    assert all(rt.database_executor._closed and rt.database_executor._active == 0 for rt in runtimes)
    assert all(not t.is_alive() for rt in runtimes for t in rt.database_executor._executor._threads)


def context(client):
    response = client.get('/auth/login')
    assert response.status_code == 200, response.text
    return re.search(r'data-csrf="([A-Za-z0-9_-]+)"',response.text).group(1)


def login(client, username='admin', password=PASSWORD, *, proof=None):
    proof = context(client) if proof is None else proof
    return client.post('/auth/login',json={'username':username,'password':password},
        headers={'Origin':str(client.base_url).rstrip('/'),'X-CSRF-Token':proof})


def logout(client, proof, *, cookie=None):
    headers={'Origin':str(client.base_url).rstrip('/'),'X-CSRF-Token':proof}
    if cookie is not None:
        headers['Cookie']=cookie
    return client.post('/auth/logout',headers=headers)


@pytest.mark.parametrize('mode',['local-development','deployed'])
def test_complete_login_cookies_me_csrf_logout(setup_http,mode):
    client,app,rt,clock=setup_http(mode)
    assert client.get('/health').json()=={'status':'ok'}
    proof=context(client)
    page=client.get('/auth/login')
    assert 'Content-Security-Policy' in page.headers
    assert 'maxlength=' not in page.text  # HTML UTF-16 limits must not truncate valid Unicode code points
    assert client.get('/auth/login.js').status_code==200
    proof=re.search(r'data-csrf="([A-Za-z0-9_-]+)"',page.text).group(1)
    result=login(client,proof=proof)
    assert result.status_code==200
    proof=result.json()['csrf_token']
    session=client.cookies.get(rt.settings.session_cookie_name)
    assert session and session not in result.text
    assert client.cookies.get(login_cookie_name(rt.settings)) is None
    cookies=result.headers.get_list('set-cookie')
    session_header=next(h for h in cookies if h.startswith(rt.settings.session_cookie_name+'='))
    assert 'HttpOnly' in session_header and 'SameSite=lax' in session_header and 'Path=/' in session_header
    assert 'Domain=' not in session_header and 'Max-Age=' not in session_header and 'expires=' not in session_header.lower()
    assert ('Secure' in session_header)==rt.settings.secure_cookie
    assert client.get('/auth/me').json()=={'id':1,'username':'admin','role':'Administrator'}
    assert client.get('/auth/csrf').json()=={'csrf_token':proof}
    result=logout(client,proof)
    assert result.status_code==204 and not result.content
    assert 'Max-Age=0' in result.headers['set-cookie']
    assert client.get('/auth/me').status_code==401
    assert logout(client,proof,cookie=f'{rt.settings.session_cookie_name}={session}').status_code==204
    for response in [page,result,client.get('/auth/me')]:assert response.headers['cache-control']=='no-store'
    with rt.engine.connect() as c:
        assert c.exec_driver_sql('PRAGMA integrity_check').scalar()=='ok'
        assert c.exec_driver_sql('PRAGMA foreign_key_check').all()==[]


@pytest.mark.parametrize('username,password',[('admin','wrong'),('unknown',PASSWORD),('disabled',PASSWORD)])
def test_generic_credentials_and_existing_conflict(setup_http,username,password):
    client,app,rt,clock=setup_http()
    result=login(client,username,password)
    assert result.status_code==401 and result.json()=={'detail':'unauthenticated'}
    assert login(client).status_code==200
    assert login(client).status_code==409


@pytest.mark.parametrize('mode',['local-development','deployed'])
@pytest.mark.parametrize('cookie,expected',[('',401),('nm_session=bad',400),('nm_session=abc; nm_session=def',400),
    ('nm_session="bad"',400),('nm_session=',400)])
def test_missing_malformed_duplicate_cookie(setup_http,mode,cookie,expected):
    client,app,rt,clock=setup_http(mode)
    cookie=cookie.replace('nm_session',rt.settings.session_cookie_name)
    result=client.post('/auth/logout',headers={'Cookie':cookie,'Origin':rt.settings.external_origin})
    assert result.status_code==expected
    assert 'Max-Age=0' in result.headers['set-cookie']


def test_csrf_failures_no_touch_no_revocation_and_missing_row(setup_http):
    client,app,rt,clock=setup_http()
    result=login(client);proof=result.json()['csrf_token'];token=client.cookies.get('nm_session')
    clock.now+=1
    for bad in ['', 'wrong', rt.auth.proofs.new_session().csrf_proof]:
        result=logout(client,bad)
        assert result.status_code==403 and 'set-cookie' not in result.headers
    record=rt.auth.store.sessions.lookup(rt.auth.proofs.digest(token))
    assert record.last_seen_at_us==clock.now-1 and record.revoked_at_us is None
    assert client.post('/auth/login',json={},headers={'Origin':rt.settings.external_origin}).status_code==403
    material=rt.auth.proofs.new_session()
    result=logout(client,material.csrf_proof,cookie='nm_session='+material.token)
    assert result.status_code==401 and 'Max-Age=0' in result.headers['set-cookie']
    assert logout(client,proof).status_code==401  # response removed the browser session cookie


@pytest.mark.parametrize('headers,status',[
    ({'Host':'attacker.invalid'},400),({'Origin':'https://attacker.invalid'},403),
    ({'Origin':'null','Referer':'http://127.0.0.1:8000/path'},403),
    ({'Referer':'http://127.0.0.1:8000/path'},200),
    ({'Referer':'http://127.0.0.1:8000.attacker.invalid/path'},403),
    ({'Origin':'http://127.0.0.1:8001'},403),({},403)])
def test_host_origin_referer(setup_http,headers,status):
    client,app,rt,clock=setup_http()
    proof=context(client)
    result=client.post('/auth/login',json={'username':'admin','password':PASSWORD},headers={'X-CSRF-Token':proof,**headers})
    assert result.status_code==status


@pytest.mark.parametrize('mode',['local-development','deployed'])
@pytest.mark.parametrize('method',['POST','PUT','PATCH','DELETE'])
def test_capability_direct_http_denial_does_not_touch(setup_http,mode,method):
    client,app,rt,clock=setup_http(mode,sentinels=True)
    result=login(client,'viewer');proof=result.json()['csrf_token'];token=client.cookies.get(rt.settings.session_cookie_name)
    assert client.get('/test/read').json()=={'role':'Viewer'}
    clock.now+=1
    result=client.request(method,'/test/manage',headers={'Origin':rt.settings.external_origin,'X-CSRF-Token':proof})
    assert result.status_code==403
    assert rt.auth.store.sessions.lookup(rt.auth.proofs.digest(token)).last_seen_at_us==clock.now-1
    # CSRF rejection precedes the atomic touch even for Administrator.
    client.cookies.clear()
    result=login(client);proof=result.json()['csrf_token']
    assert client.request(method,'/test/manage',headers={'Origin':rt.settings.external_origin}).status_code==403
    assert client.request(method,'/test/manage',headers={'Origin':rt.settings.external_origin,'X-CSRF-Token':proof}).status_code==200


@pytest.mark.parametrize('peer',['127.0.0.2','192.0.2.9','::1'])
def test_untrusted_actual_peer_forged_https_and_client(setup_http,peer):
    client,app,rt,clock=setup_http('deployed',peer=peer,sentinels=True)
    assert client.get('/auth/login').status_code==400
    assert client.get('/health').status_code==200


@pytest.mark.parametrize('change',[
    {'x-forwarded-proto':None},{'x-forwarded-host':None},{'x-forwarded-for':None},
    {'x-forwarded-proto':'http'},{'x-forwarded-proto':'https,http'},
    {'x-forwarded-host':'attacker.invalid'},{'x-forwarded-for':'not-an-ip'},
    {'x-forwarded-for':'192.0.2.1,192.0.2.2'},{'x-forwarded-for':'192.0.2.1:123'},
    {'x-forwarded-for':' 192.0.2.1'},{'forwarded':'for=192.0.2.1;proto=https'},
    {'x-forwarded-port':'8443'},{'x-forwarded-other':'test'},{'x-real-ip':'192.0.2.1'},
])
def test_deployed_forwarding_strict_set_and_syntax(setup_http,change):
    client,app,rt,clock=setup_http('deployed')
    for name,value in change.items():
        if value is None:del client.headers[name]
        else:client.headers[name]=value
    result=client.get('/auth/login')
    assert result.status_code==400 and 'set-cookie' not in result.headers


@pytest.mark.parametrize('header,values',[
    ('x-forwarded-proto',['https','https']),('x-forwarded-proto',['https','http']),
    ('x-forwarded-for',['192.0.2.1','192.0.2.2']),('x-forwarded-host',['localhost:8443','localhost:8443']),
    ('host',['localhost:8443','attacker.invalid']),
])
def test_duplicate_security_headers(setup_http,header,values):
    client,app,rt,clock=setup_http('deployed')
    headers=[(name,value) for name,value in client.headers.items() if name.lower()!=header]
    headers.extend((header,value) for value in values)
    assert client.get('/auth/login',headers=headers).status_code==400


def test_original_peer_and_validated_client_and_limiter_source(setup_http):
    client,app,rt,clock=setup_http('deployed',sentinels=True)
    assert login(client).status_code==200
    result=client.get('/test/context')
    assert result.json()=={'peer':'127.0.0.1','client':'192.0.2.50','original_peer':'127.0.0.1','scheme':'https','forwarded_visible':False}
    for _ in range(29):assert client.get('/auth/login').status_code==200
    result=client.get('/auth/login')
    assert result.status_code==429 and int(result.headers['retry-after'])>0
    assert client.get('/auth/login',headers={'x-forwarded-for':'192.0.2.51'}).status_code==200


def test_local_rejects_forwarded_metadata(setup_http):
    client,app,rt,clock=setup_http()
    assert client.get('/auth/login',headers={'x-forwarded-proto':'https'}).status_code==400


def test_precise_expiry_disabled_logout_cleanup_and_clock(setup_http):
    client,app,rt,clock=setup_http()
    result=login(client);proof=result.json()['csrf_token'];token=client.cookies.get('nm_session')
    clock.now-=1
    assert client.get('/auth/me').status_code==503
    clock.now+=1+1_800_000_000
    assert client.get('/auth/me').status_code==401
    result=logout(client,proof,cookie='nm_session='+token)
    assert result.status_code==204
    record=rt.auth.store.sessions.lookup(rt.auth.proofs.digest(token))
    assert record.revoked_at_us==clock.now
    rt.auth.store.sessions.cleanup(clock.now)
    assert logout(client,proof,cookie='nm_session='+token).status_code==401


@pytest.mark.parametrize('body,content_type,status',[(b'{}','text/plain',415),(b'x'*4097,'application/json',413),
    (b'{}','application/json',422),(b'not-json','application/json',422),
    (b'{"username":"admin","password":false}','application/json',422),
    (b'{"username":null,"password":"test"}','application/json',422),
    (json.dumps({'username':'x'*129,'password':PASSWORD}).encode(),'application/json',422)])
def test_input_contracts_and_no_store(setup_http,body,content_type,status):
    client,app,rt,clock=setup_http()
    proof=context(client)
    result=client.post('/auth/login',content=body,headers={'Origin':rt.settings.external_origin,'X-CSRF-Token':proof,'Content-Type':content_type})
    assert result.status_code==status and result.headers['cache-control']=='no-store'


def test_documentation_and_production_inventory(setup_http):
    client,app,rt,clock=setup_http('deployed')
    paths=set(app.openapi()['paths'])
    assert paths=={'/health','/auth/login','/auth/login.js','/auth/me','/auth/csrf','/auth/logout',
                  '/users','/users/{user_id}/role','/users/{user_id}/disable','/users/{user_id}/reset-password',
                  '/devices','/devices/{device_id}','/devices/{device_id}/monitoring',
                  '/alerts','/alerts/{alert_id}','/alerts/{alert_id}/acknowledge',
                  '/devices/{device_id}/icmp-history',
                  '/', '/monitoring', '/monitoring/devices/{device_id}', '/administration', '/syslog',
                  '/workspace-assets/{name}', '/monitoring-snapshot',
                  '/devices/{device_id}/snmp', '/devices/{device_id}/snmp/interfaces',
                  '/devices/{device_id}/snmp/interfaces/{interface_id}',
                  '/devices/{device_id}/snmp/interfaces/{interface_id}/history',
                  '/devices/{device_id}/snmp/collections', '/syslog-events', '/syslog-events/{event_id}'}
    for path in ['/docs','/redoc','/openapi.json','/test/manage']:assert client.get(path).status_code==404
    client2,_,_,_=setup_http(docs=True)
    assert client2.get('/docs').status_code==200


def test_startup_requires_secret_database_and_raw_peer_launcher(tmp_path,monkeypatch):
    for name in list(__import__('os').environ):
        if name.startswith('NM_AUTH_'):monkeypatch.delenv(name)
    with pytest.raises(SecurityConfigError),TestClient(create_app()):pass
    settings=SecuritySettings('local-development','http://127.0.0.1:8000','127.0.0.1',(),False,SECRET)
    with pytest.raises(RuntimeError,match='raw_peer_launcher_required'),TestClient(create_app(settings=settings)):pass
    with pytest.raises(RuntimeError,match='invalid_database_configuration'),TestClient(create_app(settings=settings,database_path=tmp_path/'missing.sqlite',transport_contract=RAW_PEER_CONTRACT)):pass
    assert not (tmp_path/'missing.sqlite').exists()


@pytest.mark.parametrize('proxy_headers,workers',[(True,1),(False,2)])
def test_launcher_rejects_conflicting_proxy_and_worker_configuration(proxy_headers,workers):
    config=RawPeerConfig(create_app(),proxy_headers=proxy_headers,workers=workers)
    with pytest.raises(RuntimeError,match='invalid_server_security_configuration'):config.load()
    with pytest.raises(RuntimeError,match='proxy_rewriting_forbidden'):build_config(proxy_headers=True)


def test_commit_errors_generic_and_logout_cookie_retained(setup_http,caplog):
    import sqlite3
    client,app,rt,clock=setup_http()
    result=login(client);proof=result.json()['csrf_token'];token=client.cookies.get('nm_session')
    original=rt.engine.dialect.do_commit
    def failure(connection):raise sqlite3.OperationalError('sensitive injected driver detail')
    rt.engine.dialect.do_commit=failure
    try:
        result=logout(client,proof)
        assert result.status_code==503 and result.json()=={'detail':'service_unavailable'}
        assert 'set-cookie' not in result.headers
    finally:rt.engine.dialect.do_commit=original
    assert rt.auth.store.sessions.lookup(rt.auth.proofs.digest(token)).revoked_at_us is None
    assert token not in caplog.text and PASSWORD not in caplog.text


def test_executor_saturation_cancellation_and_shutdown(setup_http):
    client,app,rt,clock=setup_http()
    release=Event();started=[Event(),Event()]
    def work(i):
        started[i].set()
        if not release.wait(5):raise RuntimeError('test deadline')
    async def job(i):await rt.executor.run(work,i)
    jobs=[client.portal.start_task_soon(job,i) for i in range(2)]
    try:
        assert all(marker.wait(2) for marker in started)
        jobs[0].cancel()
        result=login(client)
        assert result.status_code==503 and result.headers['retry-after']=='1'
    finally:
        release.set()
        jobs[1].result(timeout=3)
    # Fixture closes lifespan and asserts executor closed/drained afterward.


async def raw_request(app, rt, proof, messages, delay=0, sent=None):
    sent=[] if sent is None else sent
    scope={'type':'http','asgi':{'version':'3.0'},'http_version':'1.1','method':'POST',
        'scheme':'http','path':'/auth/login','raw_path':b'/auth/login','root_path':'','query_string':b'',
        'client':('127.0.0.1',45000),'server':('127.0.0.1',8000),
        'headers':[(b'host',rt.settings.allowed_host.encode()),(b'origin',rt.settings.external_origin.encode()),
                   (b'content-type',b'application/json'),(b'x-csrf-token',proof.encode()),
                   (b'cookie',(login_cookie_name(rt.settings)+'='+proof).encode())]}
    if rt.settings.mode=='deployed':
        scope['headers'] += [(b'x-forwarded-proto',b'https'),(b'x-forwarded-host',rt.settings.allowed_host.encode()),(b'x-forwarded-for',b'192.0.2.50')]
    iterator=iter(messages)
    async def receive():
        if delay:await asyncio.sleep(delay)
        return next(iterator)
    async def send(message):sent.append(message)
    await app(scope,receive,send)
    return sent


@pytest.mark.parametrize('which,expected',[('bytes',413),('chunks',422),('deadline',408)])
def test_raw_asgi_body_limits_and_receive_deadline(setup_http,monkeypatch,which,expected):
    import network_monitoring.presentation.auth as transport
    client,app,rt,clock=setup_http()
    proof=context(client)
    monkeypatch.setattr(transport,'CREDENTIAL_RECEIVE_TIMEOUT_S',0.01)
    if which=='bytes':messages=[{'type':'http.request','body':b'x'*4097,'more_body':False}]
    elif which=='chunks':messages=[{'type':'http.request','body':b'','more_body':True}]*4097
    else:messages=[{'type':'http.request','body':b'{}','more_body':False}]
    sent=client.portal.call(raw_request,app,rt,proof,messages,0.1 if which=='deadline' else 0)
    start=next(message for message in sent if message['type']=='http.response.start')
    assert start['status']==expected
    with rt.engine.connect() as c:assert c.scalar(select(m.auth_sessions.c.token_digest)) is None
    # One invalid-input attempt was charged before rejection.
    assert len(rt.auth.admission._credentials._global)==1


def test_http_task_cancellation_does_not_claim_login_success(setup_http):
    client,app,rt,clock=setup_http()
    proof=context(client)
    started,release=Event(),Event()
    verifier=rt.auth.passwords.passwords
    original=verifier.verify
    def blocked(*args,**kwargs):
        started.set()
        if not release.wait(5):raise RuntimeError('test deadline')
        return original(*args,**kwargs)
    verifier.verify=blocked
    async def scenario():
        messages=[{'type':'http.request','body':json.dumps({'username':'admin','password':PASSWORD}).encode(),'more_body':False}]
        task=asyncio.create_task(raw_request(app,rt,proof,messages))
        try:
            assert await asyncio.to_thread(started.wait,3)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):await task
            assert rt.executor._active==1
            with rt.engine.connect() as c:assert c.scalar(select(m.auth_sessions.c.token_digest)) is None
        finally:
            release.set()
    try:client.portal.call(scenario)
    finally:verifier.verify=original


def test_login_and_credential_limiters_remain_independent(setup_http):
    client,app,rt,clock=setup_http()
    proof=context(client)
    for _ in range(5):assert login(client,'admin','wrong',proof=proof).status_code==401
    result=login(client,'admin','wrong',proof=proof)
    assert result.status_code==429 and int(result.headers['retry-after'])>0
    assert client.get('/auth/login').status_code==200


def test_real_loopback_http_security_and_actual_source(setup_http):
    import base64
    import http.client
    from http.cookies import SimpleCookie
    import os
    import socket
    import subprocess
    import sys
    import time
    client,app,rt,clock=setup_http('deployed')
    with socket.socket() as listener:
        listener.bind(('127.0.0.1',0));port=listener.getsockname()[1]
    environment=dict(os.environ)
    environment.update(NM_AUTH_MODE='deployed',NM_AUTH_ORIGIN='https://localhost:8443',NM_AUTH_BIND='127.0.0.1',
        NM_AUTH_DOCS='false',NM_AUTH_WORKERS='1',WEB_CONCURRENCY='1',NM_AUTH_TRUSTED_PROXIES='127.0.0.1',
        NM_AUTH_SECRET=base64.urlsafe_b64encode(SECRET).decode().rstrip('='),NM_DATABASE_PATH=rt.engine.url.database)
    process=subprocess.Popen([sys.executable,'-m','network_monitoring.serve','--no-proxy-headers','--port',str(port)],
                             env=environment,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    def request(path,headers=None,body=None,source='127.0.0.1',method='GET'):
        connection=http.client.HTTPConnection('127.0.0.1',port,timeout=3,source_address=(source,0))
        try:
            connection.request(method,path,body=body,headers=headers or {})
            response=connection.getresponse()
            result_headers=dict(response.getheaders())
            result_headers['set-cookie-all']=[v for k,v in response.getheaders() if k.lower()=='set-cookie']
            return response.status,result_headers,response.read()
        finally:connection.close()
    try:
        deadline=time.monotonic()+15
        while True:
            if process.poll() is not None:pytest.fail('supported launcher exited before readiness')
            try:
                assert request('/health')[0]==200
                break
            except OSError:
                if time.monotonic()>=deadline:raise
                time.sleep(0.05)
        valid={'Host':'localhost:8443','X-Forwarded-Proto':'https','X-Forwarded-Host':'localhost:8443',
               'X-Forwarded-For':'192.0.2.50'}
        assert request('/auth/login',{'Host':'localhost:8443'})[0]==400
        assert request('/auth/login',valid,source='127.0.0.2')[0]==400
        assert request('/auth/login',dict(valid,**{'X-Forwarded-Proto':'http'}))[0]==400
        assert request('/auth/login',dict(valid,Host='attacker.invalid'))[0]==400
        status,headers,body=request('/auth/login',valid)
        assert status==200 and headers['cache-control']=='no-store'
        proof=re.search(rb'data-csrf="([A-Za-z0-9_-]+)"',body).group(1).decode()
        cookies=SimpleCookie();cookies.load(headers['set-cookie'])
        context_cookie='__Host-nm_login_csrf='+cookies['__Host-nm_login_csrf'].value
        auth_headers=dict(valid,Origin='https://localhost:8443',Cookie=context_cookie,
                          **{'Content-Type':'application/json','X-CSRF-Token':proof})
        status,headers,body=request('/auth/login',auth_headers,json.dumps({'username':'admin','password':PASSWORD}),method='POST')
        assert status==200
        # This explicit header transport is a backend HTTP check, not a browser
        # Secure-cookie/TLS claim. Keep all material in test memory only.
        session_header=next(h for h in headers['set-cookie-all'] if h.startswith('__Host-nm_session='))
        parsed=SimpleCookie();parsed.load(session_header)
        session_cookie='__Host-nm_session='+parsed['__Host-nm_session'].value
        session_proof=json.loads(body)['csrf_token']
        protected=dict(valid,Cookie=session_cookie)
        assert json.loads(request('/auth/me',protected)[2])=={'id':1,'username':'admin','role':'Administrator'}
        unsafe=dict(protected,Origin='https://localhost:8443',**{'X-CSRF-Token':session_proof})
        assert request('/auth/logout',dict(unsafe,Origin='https://attacker.invalid'),method='POST')[0]==403
        assert request('/auth/logout',unsafe,method='POST')[0]==204
        assert request('/auth/logout',unsafe,method='POST')[0]==204
        assert request('/auth/me',protected)[0]==401
    finally:
        process.terminate()
        try:process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill();process.wait(timeout=5)


def test_unassigned_route_denies_by_default_without_touch(setup_http):
    client,app,rt,clock=setup_http()
    @app.get('/test/unassigned')
    async def unassigned():return {'must_not_ship':True}
    assert client.get('/test/unassigned').status_code==403
    result=login(client);token=client.cookies.get('nm_session')
    clock.now+=1
    assert client.get('/test/unassigned').status_code==403
    assert rt.auth.store.sessions.lookup(rt.auth.proofs.digest(token)).last_seen_at_us==clock.now-1


@pytest.mark.parametrize('mode',['local-development','deployed'])
def test_login_context_cookie_attributes_and_cors_absence(setup_http,mode):
    client,app,rt,clock=setup_http(mode)
    result=client.get('/auth/login')
    cookie=result.headers['set-cookie']
    assert cookie.startswith(login_cookie_name(rt.settings)+'=')
    assert 'HttpOnly' in cookie and 'SameSite=lax' in cookie and 'Path=/' in cookie
    assert ('Secure' in cookie)==rt.settings.secure_cookie
    assert 'Domain=' not in cookie and 'Max-Age=' not in cookie and 'expires=' not in cookie.lower()
    assert 'access-control-allow-origin' not in result.headers


@pytest.mark.parametrize('name,values',[('Origin',['http://127.0.0.1:8000','http://127.0.0.1:8000']),
                                      ('X-CSRF-Token',['wrong','wrong'])])
def test_duplicate_origin_and_proof_fail_before_touch(setup_http,name,values):
    client,app,rt,clock=setup_http()
    result=login(client);proof=result.json()['csrf_token'];token=client.cookies.get('nm_session')
    clock.now+=1
    headers=[('Origin',rt.settings.external_origin),('X-CSRF-Token',proof)]
    headers=[(key,value) for key,value in headers if key.lower()!=name.lower()]
    headers.extend((name,value) for value in values)
    assert client.post('/auth/logout',headers=headers).status_code==403
    assert rt.auth.store.sessions.lookup(rt.auth.proofs.digest(token)).last_seen_at_us==clock.now-1


@pytest.mark.parametrize('arguments',[[],['--proxy-headers'],['--no-proxy-headers','--workers','2'],
    ['--no-proxy-headers','--host','0.0.0.0'],['--no-proxy-headers','--forwarded-allow-ips','*']])
def test_supported_launcher_rejects_unsafe_cli(arguments):
    import subprocess,sys
    result=subprocess.run([sys.executable,'-m','network_monitoring.serve',*arguments],capture_output=True,timeout=10)
    assert result.returncode==2


def test_supported_config_enforces_raw_peer_mode(monkeypatch):
    import base64
    values={'NM_AUTH_MODE':'deployed','NM_AUTH_ORIGIN':'https://localhost:8443','NM_AUTH_BIND':'127.0.0.1',
            'NM_AUTH_TRUSTED_PROXIES':'127.0.0.1','NM_AUTH_DOCS':'false','NM_AUTH_WORKERS':'1','WEB_CONCURRENCY':'1',
            'NM_AUTH_SECRET':base64.urlsafe_b64encode(SECRET).decode().rstrip('=')}
    for name,value in values.items():monkeypatch.setenv(name,value)
    config=build_config()
    config.load()
    assert config.proxy_headers is False and config.workers==1 and not config.access_log
    assert 'ProxyHeadersMiddleware' not in type(config.loaded_app).__name__
    monkeypatch.setenv('WEB_CONCURRENCY','2')
    with pytest.raises(SecurityConfigError):build_config()


def test_missing_session_protected_route_and_get_mutation(setup_http):
    client,app,rt,clock=setup_http(sentinels=True)
    assert client.get('/test/read').status_code==401
    result=login(client);token=client.cookies.get('nm_session')
    clock.now+=1
    assert client.get('/test/manage').status_code==405
    assert rt.auth.store.sessions.lookup(rt.auth.proofs.digest(token)).last_seen_at_us==clock.now-1


def test_startup_failure_drains_allocated_executor(tmp_path,monkeypatch):
    import network_monitoring.infrastructure.auth.runtime as composition
    from network_monitoring.infrastructure.security.hash_executor import HashExecutor
    instances=[]
    database_instances=[]
    from network_monitoring.infrastructure.auth.database_work import DatabaseExecutor
    class TrackedDatabase(DatabaseExecutor):
        def __init__(self):
            super().__init__();database_instances.append(self)
    class Tracked(HashExecutor):
        def __init__(self):
            super().__init__();instances.append(self)
    def failure():raise RuntimeError('injected_startup_failure')
    monkeypatch.setattr(composition,'HashExecutor',Tracked)
    monkeypatch.setattr(composition,'DatabaseExecutor',TrackedDatabase)
    monkeypatch.setattr(composition,'Argon2Passwords',failure)
    path=tmp_path/'startup.sqlite'
    cfg=Config(str(Path(__file__).resolve().parents[1]/'alembic.ini'));cfg.attributes['database_path']=path
    command.upgrade(cfg,'head')
    settings=SecuritySettings('local-development','http://127.0.0.1:8000','127.0.0.1',(),False,SECRET)
    with pytest.raises(RuntimeError,match='injected_startup_failure'),TestClient(create_app(
            settings=settings,database_path=path,transport_contract=RAW_PEER_CONTRACT)):pass
    assert len(instances)==1 and instances[0]._closed and instances[0]._active==0
    assert len(database_instances)==1 and database_instances[0]._closed and database_instances[0]._active==0


def test_cancelled_http_insert_can_commit_without_delivering_token(setup_http):
    client,app,rt,clock=setup_http()
    proof=context(client)
    started,release,done=Event(),Event(),Event()
    original=rt.auth.store.insert
    def in_flight(*args):
        started.set()
        if not release.wait(5):raise RuntimeError('test insert deadline')
        try:return original(*args)
        finally:done.set()
    rt.auth.store.insert=in_flight
    async def scenario():
        messages=[{'type':'http.request','body':json.dumps({'username':'admin','password':PASSWORD}).encode(),'more_body':False}]
        sent=[]
        task=asyncio.create_task(raw_request(app,rt,proof,messages,sent=sent))
        try:
            assert await asyncio.to_thread(started.wait,3)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):await task
            assert sent==[]  # no success headers, cookie or token was delivered
        finally:
            release.set()
        assert await asyncio.to_thread(done.wait,3)
        with rt.engine.connect() as c:
            rows=c.execute(select(m.auth_sessions)).mappings().all()
            assert len(rows)==1 and len(rows[0]['token_digest'])==64
        assert sent==[]
    try:client.portal.call(scenario)
    finally:
        release.set()
        rt.auth.store.insert=original


async def db_http_request(app, rt, token=None, *, path='/auth/csrf', body=b'', proof=None):
    """Local raw ASGI request; never print or return fixture secret material."""
    headers=[(b'host',rt.settings.allowed_host.encode())]
    if token is not None:headers.append((b'cookie',('nm_session='+token).encode()))
    if proof is not None:
        headers.extend([(b'cookie',('nm_login_csrf='+proof).encode()),
            (b'origin',rt.settings.external_origin.encode()),(b'x-csrf-token',proof.encode()),
            (b'content-type',b'application/json')])
    scope={'type':'http','asgi':{'version':'3.0','spec_version':'2.3'},'http_version':'1.1',
        'scheme':'http','method':'POST' if body else 'GET','path':path,'raw_path':path.encode(),
        'root_path':'','query_string':b'','client':('127.0.0.1',45000),
        'server':('127.0.0.1',8000),'headers':headers}
    response={'status':None,'headers':{},'body':b''}
    async def receive():return {'type':'http.request','body':body,'more_body':False}
    async def send(message):
        if message['type']=='http.response.start':
            response['status']=message['status'];response['headers']=dict(message['headers'])
        elif message['type']=='http.response.body':response['body']+=message.get('body',b'')
    await app(scope,receive,send)
    return response


def test_db_all_http_storage_paths_use_shared_executor(setup_http):
    from functools import wraps
    from threading import current_thread
    client,app,rt,clock=setup_http(sentinels=True)
    observed=[]
    assert rt.auth._db_work.__self__ is rt.database_executor
    def record(name, operation):
        @wraps(operation)
        def call(*args,**kwargs):
            observed.append((name,current_thread().name))
            return operation(*args,**kwargs)
        return call
    for name in ['account','insert','resolve','revoke','cleanup']:
        setattr(rt.auth.store,name,record(name,getattr(rt.auth.store,name)))
    rt.username=record('username',rt.username)
    assert client.get('/auth/login').status_code==200 and observed==[]
    result=login(client);proof=result.json()['csrf_token']
    assert client.get('/auth/me').status_code==200
    assert client.get('/auth/csrf').status_code==200
    assert client.get('/test/read').status_code==200
    assert client.post('/test/manage',headers={'Origin':rt.settings.external_origin,'X-CSRF-Token':proof}).status_code==200
    before=len(observed)
    assert login(client).status_code==409
    assert [name for name,_ in observed[before:]]==['resolve']
    assert logout(client,proof).status_code==204
    client.portal.call(rt.auth.cleanup)
    assert {name for name,_ in observed}=={'account','insert','resolve','username','revoke','cleanup'}
    assert all(thread.startswith('nm-auth-db') for _,thread in observed)


def test_db_http_overload_cancellation_reproduction(setup_http):
    from threading import Lock
    client,app,rt,clock=setup_http()
    login(client);token=client.cookies.get('nm_session')
    async def scenario():
        loop=asyncio.get_running_loop()
        all_started=asyncio.Event();release=Event();lock=Lock()
        original=rt.auth.store.resolve
        db=rt.database_executor
        submit=db._executor.submit
        natives=[];entered=0;peak=0;queue_peak=0
        def observed_submit(*args,**kwargs):
            nonlocal peak,queue_peak
            native=submit(*args,**kwargs);natives.append(native)
            peak=max(peak,db._active)
            queue_peak=max(queue_peak,db._executor._work_queue.qsize())
            return native
        def held(*args):
            nonlocal entered
            with lock:
                entered+=1
                if entered==32:loop.call_soon_threadsafe(all_started.set)
            if not release.wait(10):raise RuntimeError('test synchronization deadline')
            return original(*args)
        db._executor.submit=observed_submit;rt.auth.store.resolve=held
        jobs=[asyncio.create_task(db_http_request(app,rt,token)) for _ in range(32)]
        rejected=0;queue_samples=[]
        try:
            await asyncio.wait_for(all_started.wait(),5)
            assert db._active==32 and db._executor._work_queue.qsize()==0
            for job in jobs:job.cancel()
            cancelled=await asyncio.gather(*jobs,return_exceptions=True)
            assert all(isinstance(item,asyncio.CancelledError) for item in cancelled)
            for _ in range(3):
                # Complete every rejection while the 32 cancelled native jobs
                # remain held: no wait for admission and no new DB submissions.
                responses=await asyncio.wait_for(asyncio.gather(*[
                    db_http_request(app,rt,token) for _ in range(64)]),3)
                assert all(r['status']==503 and r['body']==b'{"detail":"service_unavailable"}' for r in responses)
                assert all(r['headers'][b'cache-control']==b'no-store' and b'set-cookie' not in r['headers'] for r in responses)
                rejected+=len(responses);queue_samples.append(db._executor._work_queue.qsize())
                assert db._active==32 and len(natives)==32 and queue_samples[-1]==0
        finally:
            release.set();rt.auth.store.resolve=original;db._executor.submit=submit
        await asyncio.gather(*[asyncio.wrap_future(native) for native in natives])
        assert db._active==0 and db._executor._work_queue.qsize()==0
        recovery=await db_http_request(app,rt,token,path='/auth/me')
        assert recovery['status']==200 and json.loads(recovery['body'])['id']==1
        assert db._active==0
        print('P4_REV01_OVERLOAD '+json.dumps({'attempted':224,'admitted':len(natives),
            'rejected_503':rejected,'cancelled_http_callers':32,'native_completed':entered,
            'peak_reservations':peak,'peak_queue_sample_during_submission':queue_peak,
            'queue_samples_during_rejected_waves':queue_samples,'reservations_after_drain':db._active,
            'recovery_status':recovery['status'],'transport':'injected ASGI; real P2 DELETE SQLite'}))
    client.portal.call(scenario)


def test_db_saturation_preserves_p1_admission_accounting(setup_http):
    from threading import Lock
    client,app,rt,clock=setup_http()
    async def scenario():
        loop=asyncio.get_running_loop();started=asyncio.Event();release=Event();lock=Lock();count=0
        def held():
            nonlocal count
            with lock:
                count+=1
                if count==32:loop.call_soon_threadsafe(started.set)
            if not release.wait(10):raise RuntimeError('test synchronization deadline')
        jobs=[asyncio.create_task(rt.database_executor.run(held)) for _ in range(32)]
        try:
            await asyncio.wait_for(started.wait(),5)
            proof=rt.auth.issue_login_context('127.0.0.1')
            body=json.dumps({'username':'admin','password':PASSWORD}).encode()
            responses=[await db_http_request(app,rt,path='/auth/login',body=body,proof=proof) for _ in range(6)]
            assert [r['status'] for r in responses]==[503]*5+[429]
            assert int(responses[-1]['headers'][b'retry-after'])>0
            assert all(b'set-cookie' not in r['headers'] for r in responses)
            assert rt.executor._active==0
            # The separate context budget remains usable under DB saturation.
            assert (await db_http_request(app,rt,path='/auth/login'))['status']==200
        finally:
            release.set();await asyncio.gather(*jobs)
        assert rt.database_executor._active==0
    client.portal.call(scenario)


def test_db_lifespan_cancellation_drains_before_disposal(tmp_path):
    async def scenario():
        path=tmp_path/'drain.sqlite'
        cfg=Config(str(Path(__file__).resolve().parents[1]/'alembic.ini'));cfg.attributes['database_path']=path
        command.upgrade(cfg,'head')
        settings=SecuritySettings('local-development','http://127.0.0.1:8000','127.0.0.1',(),False,SECRET)
        app=create_app(settings=settings,database_path=path,transport_contract=RAW_PEER_CONTRACT)
        lifespan=app.router.lifespan_context(app);await lifespan.__aenter__();rt=app.state.auth_runtime
        loop=asyncio.get_running_loop();started=asyncio.Event();joining=asyncio.Event();release=Event();disposed=[]
        original_dispose=rt.engine.dispose;original_shutdown=rt.database_executor._executor.shutdown
        def dispose():
            disposed.append(rt.database_executor._active);original_dispose()
        def shutdown(*args,**kwargs):
            loop.call_soon_threadsafe(joining.set);return original_shutdown(*args,**kwargs)
        rt.engine.dispose=dispose;rt.database_executor._executor.shutdown=shutdown
        def operation():
            loop.call_soon_threadsafe(started.set)
            if not release.wait(10):raise RuntimeError('test synchronization deadline')
            assert not disposed
            with rt.engine.connect() as c:
                assert c.exec_driver_sql('PRAGMA journal_mode').scalar()=='delete'
                assert c.exec_driver_sql('PRAGMA synchronous').scalar()==2
                assert c.exec_driver_sql('PRAGMA busy_timeout').scalar()==5000
                assert c.exec_driver_sql('PRAGMA integrity_check').scalar()=='ok'
                assert c.exec_driver_sql('PRAGMA foreign_key_check').all()==[]
        job=asyncio.create_task(rt.database_executor.run(operation))
        await asyncio.wait_for(started.wait(),5)
        closing=asyncio.create_task(lifespan.__aexit__(None,None,None))
        try:
            await asyncio.wait_for(joining.wait(),5)
            closing.cancel();await asyncio.sleep(0)
            assert not closing.done() and not disposed
            with pytest.raises(Exception,match='storage_unavailable'):
                await rt.database_executor.run(lambda:None)
        finally:release.set()
        await job
        with pytest.raises(asyncio.CancelledError):await closing
        assert disposed==[0] and rt.database_executor._active==0 and rt.executor._closed
        assert all(not t.is_alive() for t in rt.database_executor._executor._threads)
    asyncio.run(scenario())
