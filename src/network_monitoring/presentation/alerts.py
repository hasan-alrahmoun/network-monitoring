"""Minimal UC-13/UC-14 JSON API under the existing HTTP security boundary."""
from ipaddress import IPv4Address

from fastapi import APIRouter, Depends, Request

from network_monitoring.domain.permissions import Capability
from .auth import require_capability, runtime, session_token
from .security import HTTPAuthError
from .users import body, identifier

router = APIRouter(prefix='/alerts', tags=['alerts'])
reader = require_capability(Capability.READ_BUSINESS)
manager = require_capability(Capability.MANAGE_BUSINESS)


def public_alert(alert):
    return dict(id=alert.id, device_id=alert.device_id, transition_id=alert.transition_id,
        created_at=alert.created_at, status=alert.status, acknowledged_at=alert.acknowledged_at,
        acknowledged_by_id=alert.acknowledged_by_id, resolved_at=alert.resolved_at,
        device=dict(name=alert.device.name, ipv4_address=str(IPv4Address(alert.device.ipv4_address)),
                    deleted_at=alert.device.deleted_at))


def context(request, principal, capability):
    service = runtime(request).alerts
    return service, service.actor(principal, session_token(request), capability)


@router.get('')
async def list_alerts(request: Request, principal=Depends(reader)):
    values = request.query_params
    if set(values) - {'limit', 'after_id', 'status'} or len(values.multi_items()) != len(values):
        raise HTTPAuthError(422, 'invalid_request')
    limit = identifier(values.get('limit', '100'))
    after_id = identifier(values.get('after_id', '0'), zero=True)
    service, actor = context(request, principal, Capability.READ_BUSINESS)
    result, next_id = await service.list_alerts(actor, limit=limit, after_id=after_id, status=values.get('status'))
    return dict(alerts=[public_alert(a) for a in result], next_after_id=next_id)


@router.get('/{alert_id}')
async def detail(alert_id: str, request: Request, principal=Depends(reader)):
    if request.query_params:
        raise HTTPAuthError(422, 'invalid_request')
    service, actor = context(request, principal, Capability.READ_BUSINESS)
    return public_alert(await service.detail(actor, identifier(alert_id)))


@router.post('/{alert_id}/acknowledge')
async def acknowledge(alert_id: str, request: Request, principal=Depends(manager)):
    await body(request, set())
    service, actor = context(request, principal, Capability.MANAGE_BUSINESS)
    return public_alert(await service.acknowledge(actor, identifier(alert_id)))
