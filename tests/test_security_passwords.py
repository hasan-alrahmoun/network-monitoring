"""P1 input, strict native hashing and secret-safe failure regressions."""

import json
from unittest.mock import Mock
from importlib.metadata import requires

from argon2.exceptions import HashingError, VerificationError
import pytest

from network_monitoring.application.security import (
    CredentialInputError, parse_credentials, validate_password, validate_username,
)
from network_monitoring.infrastructure.security.passwords import (
    Argon2Passwords, PasswordServiceError, supported_hash,
)


def test_argon2_is_a_pinned_runtime_dependency():
    assert "argon2-cffi==25.1.0" in requires("network-monitoring")


@pytest.fixture(scope="module")
def passwords():
    return Argon2Passwords()


@pytest.fixture(scope="module")
def encoded(passwords):
    return passwords.hash("test-only Unicode 密碼 123")


@pytest.mark.parametrize("value", ["x", " " * 128, "😀" * 128, "e\u0301", "päss +![]"])
def test_login_password_preserves_input(value):
    assert validate_password(value) == value


@pytest.mark.parametrize("value", [None, 7, b"x", "", "x" * 129, "x\0", "\ud800"])
def test_invalid_password_boundaries(value):
    with pytest.raises(CredentialInputError, match="invalid_password"):
        validate_password(value)


def test_new_password_minimum():
    with pytest.raises(CredentialInputError):
        validate_password("x" * 14, new=True)
    assert validate_password("x" * 15, new=True) == "x" * 15


@pytest.mark.parametrize("value", [None, [], "", "a" * 129, "x\n", "x\x7f", "\ud800"])
def test_invalid_username(value):
    with pytest.raises(CredentialInputError):
        validate_username(value)


def test_username_is_case_sensitive_and_not_trimmed():
    assert validate_username(" Viewer 密 ") == " Viewer 密 "
    assert validate_username("😀" * 128) == "😀" * 128


def test_real_hash_profile_salt_and_verification(passwords, encoded):
    assert supported_hash(encoded)
    assert encoded.startswith("$argon2id$v=19$m=65536,t=3,p=1$")
    assert passwords.verify("test-only Unicode 密碼 123", encoded)
    assert not passwords.verify("incorrect", encoded)
    assert passwords.hash("test-only Unicode 密碼 123") != encoded


@pytest.mark.parametrize("change", [
    lambda x: x.replace("argon2id", "argon2i"),
    lambda x: x.replace("65536", "999999999999"),
    lambda x: x.replace("t=3", "t=1"),
    lambda x: x.replace("p=1", "p=4"),
    lambda x: x.replace("v=19", "v=16"),
    lambda x: x + "\n", lambda x: x + "=", lambda x: x[:-1] + "!",
    lambda x: "x" * 100000, lambda x: None, lambda x: b"blob",
])
def test_unsupported_hashes_use_dummy_only(passwords, encoded, change, monkeypatch):
    invalid = change(encoded)
    assert not supported_hash(invalid)
    verifier = Mock(return_value=True)
    monkeypatch.setattr(passwords, "_hasher", Mock(verify=verifier))
    assert not passwords.verify("private input", invalid)
    verifier.assert_called_once_with(passwords._dummy, "private input")


def test_unknown_disabled_and_correct_user_work(passwords, encoded, monkeypatch):
    verifier = Mock(return_value=True)
    monkeypatch.setattr(passwords, "_hasher", Mock(verify=verifier))
    assert not passwords.verify("private input", None)
    assert not passwords.verify("private input", encoded, enabled=False)
    assert passwords.verify("private input", encoded)
    assert [c.args[0] for c in verifier.call_args_list] == [passwords._dummy, passwords._dummy, encoded]


def test_noncanonical_base64_rejected(encoded):
    # Change unused low padding bits without changing decoded bytes.
    alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
    bad = encoded[:-1] + alphabet[alphabet.index(encoded[-1]) + 1]
    assert not supported_hash(bad)


def test_library_failure_diagnostics_do_not_expose_password(passwords, encoded, monkeypatch):
    monkeypatch.setattr(passwords, "_hasher", Mock(verify=Mock(side_effect=VerificationError("private input"))))
    with pytest.raises(PasswordServiceError) as exc:
        passwords.verify("private input", encoded)
    assert str(exc.value) == "password_service_unavailable"
    monkeypatch.setattr(passwords, "_hasher", Mock(hash=Mock(side_effect=HashingError("private input"))))
    with pytest.raises(PasswordServiceError, match="^password_service_unavailable$"):
        passwords.hash("private input long enough")


def test_bounded_json_and_redaction():
    body = json.dumps({"username": " Viewer ", "password": "秘密 password"}).encode()
    result = parse_credentials([body[:8], body[8:]])
    assert result.username == " Viewer "
    assert "秘密" not in repr(result) and "Viewer" not in repr(result)
    assert parse_credentials([body + b" " * (4096-len(body))]).password == "秘密 password"
    with pytest.raises(CredentialInputError, match="credential_body_too_large"):
        parse_credentials([body, b" " * 4096])
    with pytest.raises(CredentialInputError, match="too_many_body_chunks"):
        parse_credentials([b""] * 4097)


@pytest.mark.parametrize("body", [
    b"\xff", b"[]", b"null", b'{}', b'{"username":"x","password":false}',
    b'{"username":"x","username":"y","password":"p"}',
    b'{"username":"x","password":"p","extra":1}', b"[" * 2000,
])
def test_invalid_json_generic_errors(body):
    with pytest.raises(CredentialInputError):
        parse_credentials([body])


def test_wrong_content_type_and_chunk_type():
    with pytest.raises(CredentialInputError, match="unsupported_content_type"):
        parse_credentials([], content_type="text/plain")
    with pytest.raises(CredentialInputError, match="invalid_body_chunk"):
        parse_credentials(["password"])


def test_constructor_failure_and_memory_failure_are_safe(monkeypatch, passwords, encoded):
    monkeypatch.setattr(passwords, "_hasher", Mock(verify=Mock(side_effect=MemoryError("secret"))))
    with pytest.raises(PasswordServiceError, match="^password_service_unavailable$"):
        passwords.verify("private input", encoded)
    monkeypatch.setattr("network_monitoring.infrastructure.security.passwords.PasswordHasher",
                        Mock(return_value=Mock(hash=Mock(side_effect=HashingError("secret")))))
    with pytest.raises(PasswordServiceError, match="^password_service_unavailable$"):
        Argon2Passwords()
