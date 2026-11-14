"""Authenticated stored SNMP reads; no collection side effects."""
from fastapi import APIRouter, Depends, Request

from network_monitoring.domain.permissions import Capability
from .auth import require_capability, runtime, session_token
from .users import identifier
from .telemetry_reads import query, response

router = APIRouter(prefix='/devices', tags=['snmp'])
reader = require_capability(Capability.READ_BUSINESS)


async def retrieve(request, principal, kind, device_id, interface_id=None):
    service = runtime(request).telemetry_reads
    actor = service.actor(principal, session_token(request))
    page = await service.retrieve(actor, kind, device_id=identifier(device_id),
        interface_id=identifier(interface_id) if interface_id is not None else None, query=query(request, kind))
    return response(page, kind in {'interfaces', 'history', 'collections'})


@router.get('/{device_id}/snmp')
async def summary(device_id: str, request: Request, principal=Depends(reader)):
    return await retrieve(request, principal, 'summary', device_id)


@router.get('/{device_id}/snmp/interfaces')
async def interfaces(device_id: str, request: Request, principal=Depends(reader)):
    return await retrieve(request, principal, 'interfaces', device_id)


@router.get('/{device_id}/snmp/interfaces/{interface_id}')
async def interface(device_id: str, interface_id: str, request: Request, principal=Depends(reader)):
    return await retrieve(request, principal, 'interface', device_id, interface_id)


@router.get('/{device_id}/snmp/interfaces/{interface_id}/history')
async def history(device_id: str, interface_id: str, request: Request, principal=Depends(reader)):
    return await retrieve(request, principal, 'history', device_id, interface_id)


@router.get('/{device_id}/snmp/collections')
async def collections(device_id: str, request: Request, principal=Depends(reader)):
    return await retrieve(request, principal, 'collections', device_id)
