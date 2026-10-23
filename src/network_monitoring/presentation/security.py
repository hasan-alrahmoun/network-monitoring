"""P4 HTTP boundary. The supported server MUST disable upstream proxy rewriting."""
from dataclasses import dataclass
from ipaddress import ip_address
from urllib.parse import urlsplit

from starlette.responses import JSONResponse


@dataclass(frozen=True)
class RequestContext:
    original_peer: tuple
    peer: str
    client: str
    origin: str


class HTTPAuthError(Exception):
    def __init__(self, status, code, *, clear=False, retry_after=0):
        self.status, self.code, self.clear, self.retry_after = status, code, clear, retry_after


def header_values(scope, name):
    return [value for key, value in scope['headers'] if key.lower() == name]


def one_header(scope, name):
    values = header_values(scope, name)
    if len(values) != 1:
        raise ValueError('invalid_header')
    value = values[0].decode('ascii')
    if not value or any(ord(c) <= 32 or ord(c) >= 127 for c in value):
        raise ValueError('invalid_header')
    return value


def same_origin(scope, origin):
    try:
        origins = header_values(scope, b'origin')
        if origins:
            return one_header(scope, b'origin') == origin
        referer = one_header(scope, b'referer')
        parsed = urlsplit(referer)
        return (not parsed.username and not parsed.password and not parsed.fragment
                and f'{parsed.scheme}://{parsed.netloc}' == origin)
    except (ValueError, UnicodeError):
        return False


def cookie_value(scope, name):
    found = []
    try:
        for raw in header_values(scope, b'cookie'):
            text = raw.decode('ascii')
            if any(ord(c) < 32 or ord(c) >= 127 for c in text):
                raise ValueError('invalid_cookie')
            for item in text.split(';'):
                item = item.strip()
                if not item:
                    continue
                key, separator, value = item.partition('=')
                if not separator or not key or key.strip() != key:
                    raise ValueError('invalid_cookie')
                if key == name:
                    found.append(value)
        if len(found) > 1:
            raise ValueError('duplicate_cookie')
        return found[0] if found else None
    except (ValueError, UnicodeError):
        raise HTTPAuthError(400, 'invalid_request', clear=True) from None


def login_cookie_name(settings):
    return '__Host-nm_login_csrf' if settings.secure_cookie else 'nm_login_csrf'


def set_cookie(response, settings, name, value):
    response.set_cookie(name, value, path='/', secure=settings.secure_cookie,
                        httponly=True, samesite='lax')


def clear_cookie(response, settings, name):
    response.delete_cookie(name, path='/', secure=settings.secure_cookie,
                           httponly=True, samesite='lax')


def error_response(error, settings):
    response = JSONResponse({'detail': error.code}, status_code=error.status,
                            headers={'Cache-Control': 'no-store'})
    if error.retry_after:
        response.headers['Retry-After'] = str(error.retry_after)
    if error.clear:
        clear_cookie(response, settings, settings.session_cookie_name)
    return response


class SecurityBoundary:
    def __init__(self, app, runtime):
        self.app, self.runtime = app, runtime

    async def __call__(self, scope, receive, send):
        if scope['type'] == 'websocket':
            await send({'type': 'websocket.close', 'code': 1008})
            return
        if scope['type'] != 'http' or scope['path'] == '/health':
            await self.app(scope, receive, send)
            return
        runtime = self.runtime()
        settings = runtime.settings
        try:
            original = scope.get('client')
            if not isinstance(original, (list, tuple)) or len(original) != 2:
                raise ValueError('missing_peer')
            peer = str(ip_address(original[0]))
            if settings.mode == 'deployed':
                if peer not in settings.trusted_proxies:
                    raise ValueError('untrusted_peer')
            elif not ip_address(peer).is_loopback:
                raise ValueError('invalid_local_peer')
            if one_header(scope, b'host') != settings.allowed_host:
                raise ValueError('invalid_host')
            forwarded = {key.lower() for key, _ in scope['headers']
                         if key.lower().startswith(b'x-forwarded-')
                         or key.lower() in {b'forwarded', b'x-real-ip'}}
            if scope.get('scheme') != 'http':
                # Backend is plain HTTP on loopback; external HTTPS is validated
                # below, after original-peer trust. Unexpected upstream rewriting fails closed.
                raise ValueError('invalid_backend_transport')
            if settings.mode == 'deployed':
                approved = {b'x-forwarded-proto', b'x-forwarded-host', b'x-forwarded-for'}
                if forwarded != approved:
                    raise ValueError('invalid_forwarding_set')
                if one_header(scope, b'x-forwarded-proto') != 'https':
                    raise ValueError('insecure_request')
                if one_header(scope, b'x-forwarded-host') != settings.allowed_host:
                    raise ValueError('invalid_forwarded_host')
                value = one_header(scope, b'x-forwarded-for')
                client = str(ip_address(value))
                if client != value:
                    raise ValueError('noncanonical_client')
            else:
                if not ip_address(peer).is_loopback or forwarded:
                    raise ValueError('invalid_local_peer')
                client = peer
        except (ValueError, TypeError, UnicodeError):
            await error_response(HTTPAuthError(400, 'invalid_request'), settings)(scope, receive, send)
            return
        if scope['method'] not in {'GET', 'HEAD', 'OPTIONS'} and not same_origin(scope, settings.external_origin):
            await error_response(HTTPAuthError(403, 'forbidden'), settings)(scope, receive, send)
            return
        checked = dict(scope)
        checked['state'] = dict(scope.get('state', {}))
        checked['state']['security'] = RequestContext(tuple(original), peer, client, settings.external_origin)
        checked['scheme'] = 'https' if settings.secure_cookie else 'http'
        checked['headers'] = [(key, value) for key, value in scope['headers'] if key.lower() not in forwarded]
        async def secured_send(message):
            if message['type'] == 'http.response.start':
                message = dict(message)
                message['headers'] = [(k, v) for k, v in message.get('headers', []) if k.lower() != b'cache-control']
                message['headers'].append((b'cache-control', b'no-store'))
            await send(message)
        await self.app(checked, receive, secured_send)
