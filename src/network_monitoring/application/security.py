"""Bounded credential input contracts; no HTTP or persistence dependencies."""

from dataclasses import dataclass, field
from collections.abc import Iterable
import json
import unicodedata


class CredentialInputError(ValueError):
    """Safe diagnostic code, never credential content."""


def validate_password(value: str, *, new: bool = False) -> str:
    if not isinstance(value, str) or not (15 if new else 1) <= len(value) <= 128:
        raise CredentialInputError("invalid_password")
    try:
        valid = len(value.encode("utf-8")) <= 512 and "\x00" not in value
    except UnicodeError:
        valid = False
    if not valid:
        raise CredentialInputError("invalid_password")
    return value


def validate_username(value: str) -> str:
    if not isinstance(value, str) or not 1 <= len(value) <= 128:
        raise CredentialInputError("invalid_username")
    try:
        valid = len(value.encode("utf-8")) <= 512 and not any(
            unicodedata.category(char) == "Cc" for char in value)
    except UnicodeError:
        valid = False
    if not valid:
        raise CredentialInputError("invalid_username")
    return value


@dataclass(frozen=True, repr=False)
class Credentials:
    username: str = field(repr=False)
    password: str = field(repr=False)


def parse_credentials(chunks: Iterable[bytes], *, content_type: str = "application/json") -> Credentials:
    """Consume streamed chunks without trusting Content-Length; cap retained bytes.

    HTTP integration must bound receive time independently (P4). After this
    bounded parse, reserve exactly once with the validated username, or None for
    invalid input; no database lookup/hash occurs before admission. Parsing alone
    does not admit a request or issue credentials.
    """
    if content_type.lower().strip() != "application/json":
        raise CredentialInputError("unsupported_content_type")
    body = bytearray()
    for count, chunk in enumerate(chunks, 1):
        if count > 4096:
            raise CredentialInputError("too_many_body_chunks")
        if not isinstance(chunk, bytes):
            raise CredentialInputError("invalid_body_chunk")
        if len(chunk) > 4096 - len(body):
            raise CredentialInputError("credential_body_too_large")
        body.extend(chunk)

    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise CredentialInputError("duplicate_field")
            result[key] = value
        return result

    try:
        obj = json.loads(body.decode("utf-8"), object_pairs_hook=unique)
    except (UnicodeError, ValueError, RecursionError):
        raise CredentialInputError("invalid_credential_json") from None
    if type(obj) is not dict or set(obj) != {"username", "password"}:
        raise CredentialInputError("invalid_credential_fields")
    return Credentials(validate_username(obj["username"]), validate_password(obj["password"]))
