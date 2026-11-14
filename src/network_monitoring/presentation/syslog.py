"""Authenticated Syslog event reads, preserving original association and bytes."""
from fastapi import APIRouter, Depends, Request

from network_monitoring.domain.permissions import Capability
from .auth import require_capability, runtime, session_token
from .users import identifier
from .telemetry_reads import query, response

router = APIRouter(prefix='/syslog-events', tags=['syslog'])
reader = require_capability(Capability.READ_BUSINESS)


async def retrieve(request, principal, kind, event_id=None):
    service = runtime(request).telemetry_reads
    actor = service.actor(principal, session_token(request))
    page = await service.retrieve(actor, kind,
        event_id=identifier(event_id) if event_id is not None else None, query=query(request, kind))
    return response(page, kind == 'events')


@router.get('')
async def events(request: Request, principal=Depends(reader)):
    return await retrieve(request, principal, 'events')


@router.get('/{event_id}')
async def event(event_id: str, request: Request, principal=Depends(reader)):
    return await retrieve(request, principal, 'event', event_id)
