"""Encryption of the gateway's local interface."""

import base64
import hashlib
import json
from typing import Any

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from .exceptions import Km200DecryptionError

BLOCK_SIZE = 16


def derive_key(device_password: str, constant: bytes, pairing_password: str) -> bytes:
    """Return the key; an empty pairing password gives the key for pairing itself."""
    device = device_password.replace("-", "").strip().encode()
    return (
        hashlib.md5(device + constant, usedforsecurity=False).digest()
        + hashlib.md5(
            constant + pairing_password.encode(), usedforsecurity=False
        ).digest()
    )


def encrypt(key: bytes, content: dict[str, Any]) -> bytes:
    """Encrypt a request body."""
    data = json.dumps(content, separators=(",", ":")).encode()
    data += bytes(-len(data) % BLOCK_SIZE)
    encryptor = _cipher(key).encryptor()
    return base64.b64encode(encryptor.update(data) + encryptor.finalize())


def decrypt(key: bytes, body: bytes) -> dict[str, Any]:
    """Decrypt a response body."""
    decryptor = _cipher(key).decryptor()
    try:
        # The gateway puts an empty line in front of the text.
        data = decryptor.update(base64.b64decode(body.strip(), validate=True))
        content = json.loads((data + decryptor.finalize()).rstrip(b"\0"))
    except (ValueError, RecursionError) as err:
        raise Km200DecryptionError("The answer cannot be decrypted") from err
    if not isinstance(content, dict):
        raise Km200DecryptionError("The answer is not an object")
    return content


def _cipher(key: bytes) -> Cipher[modes.ECB]:
    return Cipher(algorithms.AES(key), modes.ECB())
