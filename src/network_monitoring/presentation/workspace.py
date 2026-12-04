"""Authenticated PB-13 HTML shell and bounded monitoring API; existing auth only."""
from pathlib import Path
from fastapi import APIRouter, Depends, Request
from starlette.responses import HTMLResponse, Response
from network_monitoring.domain.permissions import Capability
from network_monitoring.infrastructure.persistence.workspace import WorkspaceRepository
from .auth import require_capability, runtime, session_token
from .security import HTTPAuthError
from .users import identifier

router = APIRouter()
reader = require_capability(Capability.READ_BUSINESS)
manager = require_capability(Capability.MANAGE_BUSINESS)
ASSETS = Path(__file__).with_name('workspace_assets')
FILES = {'workspace.js': 'text/javascript', 'workspace.css': 'text/css',
         'manrope.woff2': 'font/woff2', 'mono.woff2': 'font/woff2'}


def shell():
    response = HTMLResponse((ASSETS / 'index.html').read_text(encoding='utf-8'))
    response.headers['Content-Security-Policy'] = ("default-src 'none'; script-src 'self'; "
        "style-src 'self'; font-src 'self'; connect-src 'self'; img-src 'self'; "
        "form-action 'self'; base-uri 'none'; frame-ancestors 'none'")
    return response


@router.get('/')
@router.get('/monitoring')
@router.get('/syslog')
async def monitoring(principal=Depends(reader)):
    return shell()


@router.get('/monitoring/devices/{device_id}')
async def device_page(device_id: str, request: Request, principal=Depends(reader)):
    service = runtime(request).devices
    actor = service.actor(principal, session_token(request), Capability.READ_BUSINESS)
    await service.detail(actor, identifier(device_id))
    return shell()


@router.get('/administration')
async def administration(principal=Depends(manager)):
    return shell()


@router.get('/workspace-assets/{name}')
async def asset(name: str, principal=Depends(reader)):
    if name not in FILES:
        raise HTTPAuthError(404, 'not_found')
    return Response((ASSETS / name).read_bytes(), media_type=FILES[name])


@router.get('/monitoring-snapshot')
async def snapshot(request: Request, principal=Depends(reader)):
    values = request.query_params
    if (set(values) - {'limit', 'after_id', 'q', 'device_id', 'alert_after_id'} or
            len(values.multi_items()) != len(values)):
        raise HTTPAuthError(422, 'invalid_request')
    limit = identifier(values.get('limit', '50'))
    query = values.get('q', '')
    if limit > 100 or len(query) > 120 or any(ord(ch) < 32 for ch in query):
        raise HTTPAuthError(422, 'invalid_request')
    rt = runtime(request)
    actor = rt.icmp_history.actor(principal, session_token(request))
    return await rt.database_executor.run(WorkspaceRepository(rt.engine).retrieve, actor, rt.auth._now,
        limit=limit, after_id=identifier(values.get('after_id', '0'), zero=True), query=query,
        device_id=identifier(values['device_id']) if 'device_id' in values else None,
        alert_after_id=identifier(values.get('alert_after_id', '0'), zero=True))
