import base64
import hashlib
import hmac
import secrets
import struct
import time
import zlib
from collections.abc import Iterable


def _uint16(value: int) -> bytes:
    return struct.pack("<H", value)


def _uint32(value: int) -> bytes:
    return struct.pack("<I", value)


def _string(value: str | bytes) -> bytes:
    raw = value.encode("utf-8") if isinstance(value, str) else value
    return _uint16(len(raw)) + raw


def _service(service_type: int, privileges: dict[int, int], *identifiers: str) -> bytes:
    packed_privileges = _uint16(len(privileges))
    for privilege, expiry in sorted(privileges.items()):
        packed_privileges += _uint16(privilege) + _uint32(expiry)
    return _uint16(service_type) + packed_privileges + b"".join(_string(value) for value in identifiers)


def _build_access_token(
    app_id: str,
    app_certificate: str,
    services: Iterable[bytes],
    expires_in_seconds: int = 3600,
) -> str:
    if len(app_id) != 32 or len(app_certificate) != 32:
        raise ValueError("Agora App ID and App Certificate must each be 32 characters.")
    try:
        bytes.fromhex(app_id)
        bytes.fromhex(app_certificate)
    except ValueError as error:
        raise ValueError("Agora App ID and App Certificate must be hexadecimal.") from error
    if not 1 <= expires_in_seconds <= 86400:
        raise ValueError("Agora token lifetime must be between 1 and 86400 seconds.")

    issued_at = int(time.time())
    salt = secrets.randbelow(99_999_999) + 1
    signing_key = hmac.new(_uint32(issued_at), app_certificate.encode("utf-8"), hashlib.sha256).digest()
    signing_key = hmac.new(_uint32(salt), signing_key, hashlib.sha256).digest()
    service_list = sorted(services, key=lambda item: struct.unpack("<H", item[:2])[0])
    signing_info = (
        _string(app_id)
        + _uint32(issued_at)
        + _uint32(expires_in_seconds)
        + _uint32(salt)
        + _uint16(len(service_list))
        + b"".join(service_list)
    )
    signature = hmac.new(signing_key, signing_info, hashlib.sha256).digest()
    payload = zlib.compress(_string(signature) + signing_info)
    return "007" + base64.b64encode(payload).decode("ascii")


def build_rtc_token(
    app_id: str,
    app_certificate: str,
    channel_name: str,
    user_id: str,
    *,
    can_publish: bool,
    expires_in_seconds: int = 3600,
) -> str:
    privileges = {1: expires_in_seconds}
    if can_publish:
        privileges.update({2: expires_in_seconds, 3: expires_in_seconds, 4: expires_in_seconds})
    rtc_service = _service(1, privileges, channel_name, user_id)
    return _build_access_token(app_id, app_certificate, [rtc_service], expires_in_seconds)


def build_rtm_token(
    app_id: str,
    app_certificate: str,
    user_id: str,
    *,
    expires_in_seconds: int = 3600,
) -> str:
    rtm_service = _service(2, {1: expires_in_seconds}, user_id)
    return _build_access_token(app_id, app_certificate, [rtm_service], expires_in_seconds)


def build_chat_user_token(
    app_id: str,
    app_certificate: str,
    user_id: str,
    *,
    expires_in_seconds: int = 3600,
) -> str:
    chat_service = _service(5, {1: expires_in_seconds}, user_id)
    return _build_access_token(app_id, app_certificate, [chat_service], expires_in_seconds)


def build_chat_app_token(
    app_id: str,
    app_certificate: str,
    *,
    expires_in_seconds: int = 3600,
) -> str:
    chat_service = _service(5, {2: expires_in_seconds}, "")
    return _build_access_token(app_id, app_certificate, [chat_service], expires_in_seconds)
