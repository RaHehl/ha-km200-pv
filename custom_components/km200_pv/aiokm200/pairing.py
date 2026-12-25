"""Pair with a gateway that has no controller yet."""

import hashlib
import secrets
import string

from aiohttp import ClientSession

from .client import Km200Client
from .crypto import derive_key
from .exceptions import (
    Km200AuthenticationError,
    Km200PairingRefusedError,
    Km200ResponseError,
)

PASSWORD_LENGTH = 16
_PASSWORD_CHARACTERS = string.ascii_letters + string.digits
_PAIRING_PATH = "/gateway/boschSHPassword"
_CONSTANT_FINGERPRINT = (
    "5c258b57b70b93dd75c0d284c7799060afba982f3f96ffd7a59d4d4e6431ecde"
)


def is_pairing_constant(value: bytes) -> bool:
    """Return if this is the value every controller needs for pairing.

    The gateway answers a wrong one like a wrong password.
    """
    return hashlib.sha256(value).hexdigest() == _CONSTANT_FINGERPRINT


def generate_password() -> str:
    """Return a new pairing password; store it before calling `pair`."""
    return "".join(secrets.choice(_PASSWORD_CHARACTERS) for _ in range(PASSWORD_LENGTH))


async def pair(
    session: ClientSession,
    host: str,
    device_password: str,
    constant: bytes,
    pairing_password: str,
    port: int = 80,
) -> None:
    """Send the pairing password.

    Repeat a lost request only with the same password: the gateway keeps a single
    one and refuses any other until it is reset.
    """
    key = derive_key(device_password, constant, "")
    try:
        await Km200Client(session, host, key, port).put(_PAIRING_PATH, pairing_password)
    except (Km200AuthenticationError, Km200ResponseError) as err:
        raise Km200PairingRefusedError(str(err)) from err
