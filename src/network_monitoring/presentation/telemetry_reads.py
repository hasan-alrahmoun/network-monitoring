"""PB-14 strict query boundary and actual UTF-8 JSON body guard."""
from starlette.responses import JSONResponse

from network_monitoring.application.telemetry_reads import ReadQuery
from .security import HTTPAuthError
from .users import identifier


def query(request, kind):
    values = request.query_params
    allowed = set()
    if kind == 'interfaces': allowed = {'limit', 'after_if_index'}
    if kind in {'history', 'collections'}:
        allowed = {'from_us', 'to_us', 'limit', 'after_collected_at', 'after_id'}
    if kind == 'events':
        allowed = {'from_us', 'to_us', 'limit', 'before_received_at', 'before_id',
                   'source_address', 'device_id', 'association', 'severity', 'parse_status'}
    if set(values)-allowed or len(values.multi_items()) != len(values):
        raise HTTPAuthError(422, 'invalid_request')
    if kind in {'history', 'collections', 'events'} and not {'from_us', 'to_us'} <= values.keys():
        raise HTTPAuthError(422, 'invalid_request')
    kwargs = {}
    for key in ('from_us', 'to_us', 'limit', 'after_if_index', 'device_id'):
        if key in values: kwargs[key] = identifier(values[key], zero=key in {'from_us', 'to_us', 'after_if_index'})
    if kind == 'events': kwargs.setdefault('limit', 50)
    for external, internal in ((('before_received_at' if kind == 'events' else 'after_collected_at'), 'cursor_time'),
                               (('before_id' if kind == 'events' else 'after_id'), 'cursor_id')):
        if external in values: kwargs[internal] = identifier(values[external], zero=internal == 'cursor_time')
    for key in ('source_address', 'association', 'parse_status'):
        if key in values: kwargs[key] = values[key]
    if 'severity' in values:
        kwargs['severity'] = 'unknown' if values['severity'] == 'unknown' else identifier(values['severity'], zero=True)
    return ReadQuery(**kwargs).validate(kind)


def response(page, listing=False):
    # Transactions have closed before serialization; never stream partial JSON.
    result = JSONResponse(page)
    if len(result.body) > (1048576 if listing else 131072):
        raise HTTPAuthError(503, 'service_unavailable')
    return result
