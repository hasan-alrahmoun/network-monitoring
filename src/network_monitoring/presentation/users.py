"""Small JSON API; capability/CSRF and bounded parsing precede use cases."""
import re

from fastapi import APIRouter, Depends, Request
from starlette.responses import JSONResponse

from network_monitoring.application.users import MAX_ID, parse_user_input
from network_monitoring.domain.permissions import Capability
from .auth import credential_chunks, require_capability, runtime, session_token
from .security import HTTPAuthError, one_header

router = APIRouter(prefix='/users', tags=['users'])
administrator = require_capability(Capability.MANAGE_USERS)


def public_user(account):
    # Deliberate allowlist; no ORM/row/dataclass serialization or private fields.
    return dict(id=account.id, username=account.username, role=account.role, enabled=account.enabled)


def identifier(value, *, zero=False):
    if (len(value) > 19 or re.fullmatch('0|[1-9][0-9]*', value, flags=re.ASCII) is None):
        raise HTTPAuthError(422, 'invalid_request')
    value = int(value)
    if not (0 if zero else 1) <= value <= MAX_ID:
        raise HTTPAuthError(422, 'invalid_request')
    return value


def context(request, principal):
    rt = runtime(request)
    return rt.users, rt.users.actor(principal, session_token(request))


async def body(request, fields, *, optional=()):
    if request.query_params:
        raise HTTPAuthError(422, 'invalid_request')
    try:
        content_type = one_header(request.scope, b'content-type')
    except (ValueError, UnicodeError):
        raise HTTPAuthError(415, 'invalid_request') from None
    if content_type.lower() != 'application/json':
        raise HTTPAuthError(415, 'invalid_request')
    return parse_user_input(await credential_chunks(request), fields, optional=optional)


@router.get('')
async def list_users(request: Request, principal=Depends(administrator)):
    values = request.query_params
    if (set(values) - {'limit', 'after_id'} or len(values.multi_items()) != len(values)):
        raise HTTPAuthError(422, 'invalid_request')
    limit = identifier(values.get('limit', '100'))
    after_id = identifier(values.get('after_id', '0'), zero=True)
    service, actor = context(request, principal)
    accounts, next_id = await service.list_users(actor, limit=limit, after_id=after_id)
    return dict(users=[public_user(a) for a in accounts], next_after_id=next_id)


@router.post('', status_code=201)
async def create_user(request: Request, principal=Depends(administrator)):
    values = await body(request, {'username', 'password', 'role'})
    service, actor = context(request, principal)
    account = await service.create(actor, **values)
    return JSONResponse(public_user(account), status_code=201)


@router.patch('/{user_id}/role')
async def change_role(user_id: str, request: Request, principal=Depends(administrator)):
    target = identifier(user_id)
    values = await body(request, {'role'})
    service, actor = context(request, principal)
    return public_user(await service.change_role(actor, target, values['role']))


@router.patch('/{user_id}/disable')
async def disable_user(user_id: str, request: Request, principal=Depends(administrator)):
    target = identifier(user_id)
    await body(request, set())
    service, actor = context(request, principal)
    return public_user(await service.disable(actor, target))


@router.post('/{user_id}/reset-password')
async def reset_password(user_id: str, request: Request, principal=Depends(administrator)):
    target = identifier(user_id)
    values = await body(request, {'password'})
    service, actor = context(request, principal)
    return public_user(await service.reset_password(actor, target, values['password']))
