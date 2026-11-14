"""P4 auth transport and reusable capability dependencies; no business routes."""
import asyncio
import html

from fastapi import APIRouter, Request
from starlette.responses import HTMLResponse, JSONResponse, Response

from network_monitoring.application.auth_ports import AuthFailure
from network_monitoring.domain.permissions import Capability
from .login_page import HTML, SCRIPT
from .security import (HTTPAuthError, cookie_value, one_header, login_cookie_name,
                       set_cookie, clear_cookie)

router = APIRouter()
# Approved design bounds bytes/chunks at 4096. Receive time was required but had
# no numeric value; this explicit five-second total transport deadline is P4's
# reviewable operational default, not a hashing/SQLite timeout change.
CREDENTIAL_RECEIVE_TIMEOUT_S = 5.0


def runtime(request):
    return request.app.state.auth_runtime


def proof_header(request):
    try:
        return one_header(request.scope, b'x-csrf-token')
    except (ValueError, UnicodeError):
        raise HTTPAuthError(403, 'forbidden') from None


def session_token(request, *, required=True):
    rt = runtime(request)
    token = cookie_value(request.scope, rt.settings.session_cookie_name)
    if token is None:
        if required:
            raise HTTPAuthError(401, 'unauthenticated', clear=True)
        return None
    # Canonical syntax before lookup or passing an optional existing session.
    rt.auth.proofs.digest(token)
    return token


def require_capability(capability):
    async def dependency(request: Request):
        rt = runtime(request)
        token = session_token(request)
        if request.method not in {'GET', 'HEAD', 'OPTIONS'}:
            return await rt.auth.verify_session_proof(token, proof_header(request), capability)
        return await rt.auth.resolve(token, capability)
    dependency.required_capability = capability
    return dependency


async def require_declared_policy(request: Request):
    # Closed inventory of handlers that implement their own explicit transport
    # contract below. Future business handlers must declare a capability dependency.
    own_contracts = {('GET', '/health'), ('GET', '/auth/login'), ('POST', '/auth/login'),
        ('GET', '/auth/login.js'), ('GET', '/auth/me'), ('GET', '/auth/csrf'), ('POST', '/auth/logout')}
    route = request.scope.get('route')
    if (request.method, getattr(route, 'path', None)) in own_contracts:
        return
    pending = list(getattr(getattr(route, 'dependant', None), 'dependencies', []))
    while pending:
        dependency = pending.pop()
        if type(getattr(dependency.call, 'required_capability', None)) is Capability:
            return
        pending.extend(dependency.dependencies)
    raise HTTPAuthError(403, 'forbidden')


async def credential_chunks(request):
    chunks = []
    retained = 0
    try:
        async with asyncio.timeout(CREDENTIAL_RECEIVE_TIMEOUT_S):
            while True:
                message = await request.receive()
                if message['type'] == 'http.disconnect':
                    raise HTTPAuthError(400, 'invalid_request')
                if message['type'] != 'http.request':
                    raise HTTPAuthError(400, 'invalid_request')
                chunk = message.get('body', b'')
                retained += len(chunk)
                if retained > 4096:
                    raise HTTPAuthError(413, 'invalid_request')
                chunks.append(chunk)
                if len(chunks) > 4096:
                    raise HTTPAuthError(422, 'invalid_request')
                if not message.get('more_body', False):
                    return chunks
    except TimeoutError:
        raise HTTPAuthError(408, 'request_timeout') from None


@router.get('/auth/login')
async def login_page(request: Request):
    rt = runtime(request)
    # Reject ambiguous session/context cookies before issuing fresh material.
    session_token(request, required=False)
    cookie_value(request.scope, login_cookie_name(rt.settings))
    proof = rt.auth.issue_login_context(request.state.security.client)
    response = HTMLResponse(HTML.format(proof=html.escape(proof, quote=True)))
    response.headers['Content-Security-Policy'] = ("default-src 'none'; script-src 'self'; "
        "connect-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'")
    set_cookie(response, rt.settings, login_cookie_name(rt.settings), proof)
    return response


@router.get('/auth/login.js')
async def login_script():
    return Response(SCRIPT, media_type='text/javascript')


@router.post('/auth/login')
async def login(request: Request):
    rt = runtime(request)
    proof = proof_header(request)
    context = cookie_value(request.scope, login_cookie_name(rt.settings))
    if not rt.auth.proofs.verify_login(context, proof, rt.auth._now()):
        raise HTTPAuthError(403, 'forbidden')
    existing = session_token(request, required=False)
    types = [value for key, value in request.scope['headers'] if key.lower() == b'content-type']
    try:
        content_type = one_header(request.scope, b'content-type') if len(types) == 1 else ''
    except (ValueError, UnicodeError):
        content_type = ''
    if content_type.lower() != 'application/json':
        # Preserve P3 invalid-input admission and its exact safe 415 mapping.
        await rt.auth.login(request.state.security.client, [], login_cookie=context,
                            login_proof=proof, existing_session=existing, content_type='invalid')
    try:
        chunks = await credential_chunks(request)
    except HTTPAuthError:
        # The read failed before P3 parsing; charge source/global once, no username.
        rt.auth._admit(rt.auth.admission.credentials(request.state.security.client, None))
        raise
    material = await rt.auth.login(request.state.security.client, chunks,
        login_cookie=context, login_proof=proof, existing_session=existing, content_type=content_type)
    response = JSONResponse({'csrf_token': material.csrf_proof})
    set_cookie(response, rt.settings, rt.settings.session_cookie_name, material.token)
    clear_cookie(response, rt.settings, login_cookie_name(rt.settings))
    return response


@router.get('/auth/me')
async def me(request: Request):
    principal = await require_capability(Capability.MANAGE_OWN_SESSION)(request)
    rt = runtime(request)
    username = await rt.database_executor.run(rt.username, principal.user_id)
    return {'id': principal.user_id, 'username': username, 'role': principal.role}


@router.get('/auth/csrf')
async def csrf(request: Request):
    token = session_token(request)
    return {'csrf_token': await runtime(request).auth.issue_session_proof(token)}


@router.post('/auth/logout')
async def logout(request: Request):
    rt = runtime(request)
    token = session_token(request)
    await rt.auth.logout(token, proof_header(request))
    response = Response(status_code=204)
    clear_cookie(response, rt.settings, rt.settings.session_cookie_name)
    return response


def map_failure(error):
    code = error.code
    if code in {'invalid_user_input', 'invalid_device_input', 'invalid_alert_input', 'invalid_history_input', 'invalid_read_input'}:
        return HTTPAuthError(422, 'invalid_request')
    if code in {'user_not_found', 'device_not_found', 'alert_not_found', 'interface_not_found', 'event_not_found'}:
        return HTTPAuthError(404, 'not_found')
    if code in {'user_conflict', 'last_administrator', 'device_conflict', 'alert_conflict'}:
        return HTTPAuthError(409, 'conflict')
    if code == 'invalid_session':
        return HTTPAuthError(400, 'invalid_request', clear=True)
    if code in {'invalid_credentials', 'unauthenticated'}:
        return HTTPAuthError(401, 'unauthenticated', clear=code == 'unauthenticated')
    if code in {'access_denied', 'csrf_invalid'}:
        return HTTPAuthError(403, 'forbidden')
    if code == 'already_authenticated':
        return HTTPAuthError(409, 'conflict')
    if code == 'rate_limited':
        return HTTPAuthError(429, 'rate_limited', retry_after=error.retry_after)
    if code == 'credential_body_too_large':
        return HTTPAuthError(413, 'invalid_request')
    if code == 'unsupported_content_type':
        return HTTPAuthError(415, 'invalid_request')
    if code.startswith('invalid_credential') or code in {'too_many_body_chunks', 'duplicate_field',
            'invalid_username', 'invalid_password', 'invalid_body_chunk'}:
        return HTTPAuthError(422, 'invalid_request')
    return HTTPAuthError(503, 'service_unavailable', retry_after=error.retry_after)
