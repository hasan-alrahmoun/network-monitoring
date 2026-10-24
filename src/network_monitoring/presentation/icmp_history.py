"""UC-10 authenticated JSON retrieval of available persisted ICMP history."""
from ipaddress import IPv4Address

from fastapi import APIRouter, Depends, Request

from network_monitoring.domain.permissions import Capability
from .auth import require_capability, runtime, session_token
from .security import HTTPAuthError
from .users import identifier

router = APIRouter(prefix='/devices', tags=['icmp-history'])
reader = require_capability(Capability.READ_BUSINESS)


def public_history(page):
    return dict(device=dict(id=page.device.id, name=page.device.name,
            ipv4_address=str(IPv4Address(page.device.ipv4_address)), deleted_at=page.device.deleted_at),
        from_us=page.from_us, to_us=page.to_us,
        checks=[dict(id=check.id, device_id=check.device_id, checked_at=check.checked_at,
                     outcome=check.outcome, rtt_ms=check.rtt_ms) for check in page.checks],
        next_cursor=None if page.next_cursor is None else dict(
            after_checked_at=page.next_cursor.after_checked_at, after_id=page.next_cursor.after_id))


@router.get('/{device_id}/icmp-history')
async def retrieve(device_id: str, request: Request, principal=Depends(reader)):
    values = request.query_params
    if (not {'from_us','to_us'} <= values.keys() or
            set(values) - {'from_us','to_us','limit','after_checked_at','after_id'} or
            len(values.multi_items()) != len(values)):
        raise HTTPAuthError(422, 'invalid_request')
    service = runtime(request).icmp_history
    actor = service.actor(principal, session_token(request))
    page = await service.retrieve(actor, identifier(device_id),
        from_us=identifier(values['from_us'], zero=True), to_us=identifier(values['to_us'], zero=True),
        limit=identifier(values.get('limit','100')),
        after_checked_at=identifier(values['after_checked_at'], zero=True) if 'after_checked_at' in values else None,
        after_id=identifier(values['after_id']) if 'after_id' in values else None)
    return public_history(page)
