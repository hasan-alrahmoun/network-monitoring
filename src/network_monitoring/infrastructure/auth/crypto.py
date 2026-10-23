"""Bounded canonical token codecs and domain-separated CSRF proofs."""
import base64
import hashlib
import hmac
import re
import secrets

from network_monitoring.application.auth_ports import AuthFailure, SessionMaterial

LOGIN_TTL_US = 600_000_000


def encode(raw):
    return base64.urlsafe_b64encode(raw).decode('ascii').rstrip('=')


def decode(value, size):
    expected = (size * 8 + 5) // 6
    if (not isinstance(value, str) or len(value) != expected
            or re.fullmatch('[A-Za-z0-9_-]+', value) is None):
        raise ValueError('invalid_encoding')
    raw = base64.b64decode(value + '=' * (-len(value) % 4), altchars=b'-_', validate=True)
    if len(raw) != size or encode(raw) != value:
        raise ValueError('invalid_encoding')
    return raw


class CryptoProofs:
    def __init__(self, secret):
        if not isinstance(secret, bytes) or not 32 <= len(secret) <= 128:
            raise ValueError('invalid_auth_secret')
        self._login_key = hmac.digest(secret, b'login-csrf\0', 'sha256')
        self._session_key = hmac.digest(secret, b'session-csrf\0', 'sha256')

    @staticmethod
    def _raw(token):
        try:
            return decode(token, 32)
        except ValueError:
            raise AuthFailure('invalid_session') from None

    def digest(self, token):
        return hashlib.sha256(self._raw(token)).hexdigest()

    def new_session(self):
        token = encode(secrets.token_bytes(32))
        return SessionMaterial(token, self.session_proof(token))

    def issue_login(self, now):
        if type(now) is not int or not 0 <= now <= 2**63-1-LOGIN_TTL_US:
            raise AuthFailure('invalid_clock')
        payload = secrets.token_bytes(32) + (now + LOGIN_TTL_US).to_bytes(8, 'big')
        return encode(payload + hmac.digest(self._login_key, payload, 'sha256'))

    def verify_login(self, cookie, proof, now):
        try:
            raw = decode(cookie, 72)
            decode(proof, 72)
        except ValueError:
            return False
        if type(now) is not int or not 0 <= now <= 2**63-1:
            return False
        expiry = int.from_bytes(raw[32:40], 'big')
        return (hmac.compare_digest(cookie, proof)
                and hmac.compare_digest(raw[40:], hmac.digest(self._login_key, raw[:40], 'sha256'))
                and now < expiry <= now + LOGIN_TTL_US)

    def session_proof(self, token):
        return encode(hmac.digest(self._session_key, self._raw(token), 'sha256'))

    def verify_session(self, token, proof):
        raw = self._raw(token)
        try:
            supplied = decode(proof, 32)
        except ValueError:
            return False
        return hmac.compare_digest(supplied, hmac.digest(self._session_key, raw, 'sha256'))
