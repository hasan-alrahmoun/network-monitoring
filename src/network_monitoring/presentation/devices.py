"""Device REST API using the existing HTTP security and bounded JSON boundary."""
from ipaddress import IPv4Address

from fastapi import APIRouter, Depends, Request
from starlette.responses import JSONResponse

from network_monitoring.application.devices import CREATE_REQUIRED, DEVICE_FIELDS, MONITORING_FIELDS
from network_monitoring.domain.permissions import Capability
from .auth import require_capability, runtime, session_token
from .security import HTTPAuthError
from .users import body, identifier

router = APIRouter(prefix='/devices', tags=['devices'])
reader = require_capability(Capability.READ_BUSINESS)
manager = require_capability(Capability.MANAGE_BUSINESS)


def public_device(device):
    config = device.monitoring
    return dict(id=device.id, name=device.name, ipv4_address=str(IPv4Address(device.ipv4_address)),
        availability_status=device.availability_status, monitoring_enabled=device.monitoring_enabled,
        monitoring=dict(icmp_enabled=config.icmp_enabled, snmp_enabled=config.snmp_enabled,
            icmp_interval_seconds=config.icmp_interval_seconds, snmp_interval_seconds=config.snmp_interval_seconds,
            snmp_community_reference=config.snmp_community_reference))


def context(request, principal, capability):
    service = runtime(request).devices
    return service, service.actor(principal, session_token(request), capability)


@router.get('')
async def list_devices(request: Request, principal=Depends(reader)):
    values = request.query_params
    if set(values) - {'limit', 'after_id'} or len(values.multi_items()) != len(values):
        raise HTTPAuthError(422, 'invalid_request')
    limit = identifier(values.get('limit', '100'))
    after_id = identifier(values.get('after_id', '0'), zero=True)
    service, actor = context(request, principal, Capability.READ_BUSINESS)
    result, next_id = await service.list_devices(actor, limit=limit, after_id=after_id)
    return dict(devices=[public_device(d) for d in result], next_after_id=next_id)


@router.get('/{device_id}')
async def detail(device_id: str, request: Request, principal=Depends(reader)):
    if request.query_params:
        raise HTTPAuthError(422, 'invalid_request')
    service, actor = context(request, principal, Capability.READ_BUSINESS)
    return public_device(await service.detail(actor, identifier(device_id)))


@router.post('', status_code=201)
async def create_device(request: Request, principal=Depends(manager)):
    values = await body(request, CREATE_REQUIRED, optional={'snmp_community_reference'})
    service, actor = context(request, principal, Capability.MANAGE_BUSINESS)
    return JSONResponse(public_device(await service.create(actor, values)), status_code=201)


@router.patch('/{device_id}')
async def update_device(device_id: str, request: Request, principal=Depends(manager)):
    values = await body(request, set(), optional=DEVICE_FIELDS)
    service, actor = context(request, principal, Capability.MANAGE_BUSINESS)
    return public_device(await service.update(actor, identifier(device_id), values))


@router.patch('/{device_id}/monitoring')
async def update_monitoring(device_id: str, request: Request, principal=Depends(manager)):
    values = await body(request, set(), optional=MONITORING_FIELDS)
    service, actor = context(request, principal, Capability.MANAGE_BUSINESS)
    return public_device(await service.update_monitoring(actor, identifier(device_id), values))


@router.delete('/{device_id}')
async def delete_device(device_id: str, request: Request, principal=Depends(manager)):
    await body(request, set())
    service, actor = context(request, principal, Capability.MANAGE_BUSINESS)
    target_id = await service.delete(actor, identifier(device_id))
    return dict(id=target_id, deleted=True)
