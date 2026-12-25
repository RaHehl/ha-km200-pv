"""HTTP client for the gateway."""

import asyncio
from contextlib import suppress
from http import HTTPStatus
from typing import Any

from aiohttp import ClientError, ClientSession, ClientTimeout

from .crypto import decrypt, encrypt
from .exceptions import (
    Km200AuthenticationError,
    Km200ConnectionError,
    Km200DecryptionError,
    Km200Error,
    Km200ResponseError,
)
from .models import MAX_RELEASE, RELEASE, Register, SystemInfo

TIMEOUT = ClientTimeout(total=60, sock_connect=10)
HEAT_PUMP_DEVICE = "8"
_RAW_PATH = "/system/busReq"


class Km200Client:
    """Read and write single values, one request at a time."""

    def __init__(
        self, session: ClientSession, host: str, key: bytes, port: int = 80
    ) -> None:
        """Store the connection data."""
        self._session = session
        self._address = f"{host}:{port}"
        self._key = key
        self._lock = asyncio.Lock()

    async def get(self, path: str) -> dict[str, Any]:
        """Return a resource; a failed request is repeated once."""
        with suppress(Km200ConnectionError, Km200DecryptionError):
            return await self._get(path)
        try:
            return await self._get(path)
        except Km200DecryptionError as err:
            # Two undecodable answers in a row are no transmission error.
            raise Km200AuthenticationError("The key does not fit") from err

    async def get_gateway_id(self) -> str:
        """Return the unique ID of the gateway."""
        return await self._get_text("/gateway/uuid")

    async def get_system_info(self) -> SystemInfo:
        """Return the identity of the gateway and the heat pump."""
        gateway_id = await self.get_gateway_id()
        gateway_model = await self._get_text("/gateway/versionHardware")
        gateway_firmware = await self._get_text("/gateway/versionFirmware")
        info = await self.get("/system/info")
        try:
            heat_pump = next(
                item for item in info["values"] if item["Tok"] == HEAT_PUMP_DEVICE
            )
            return SystemInfo(
                gateway_id=gateway_id,
                gateway_model=gateway_model,
                gateway_firmware=gateway_firmware,
                heat_pump_id=str(heat_pump["Id"]),
                heat_pump_firmware=str(heat_pump["Ver"]),
            )
        except (KeyError, StopIteration, TypeError) as err:
            raise Km200ResponseError("No heat source reported") from err

    async def read(self, register: Register) -> int:
        """Return the value of a register."""
        address = f"{register.address}{register.size:02x}"
        text = await self._get_text(f"{_RAW_PATH}?emsData={address}")
        try:
            answer = bytes.fromhex(text)
        except ValueError as err:
            raise Km200ResponseError("The answer is not hexadecimal") from err
        # The gateway repeats the address, so a mixed-up answer can be told apart.
        prefix = bytes.fromhex(f"04{address}")
        data = answer.removeprefix(prefix)
        if not answer.startswith(prefix) or len(data) != register.size:
            raise Km200ResponseError("The answer belongs to another request")
        return int.from_bytes(data)

    async def write_release(self, watts: int) -> None:
        """Release power for the heat pump."""
        if not 0 <= watts <= MAX_RELEASE:
            raise ValueError(watts)
        await self.put(_RAW_PATH, f"{RELEASE.address}{watts:04x}0000")

    async def put(self, path: str, value: str) -> None:
        """Write a resource.

        A failed write may still have arrived, so it is not repeated here. Only
        aiohttp resends the identical request after a dropped connection.
        """
        status, _ = await self._request(
            "PUT", path, encrypt(self._key, {"value": value})
        )
        if status != HTTPStatus.NO_CONTENT:
            raise _error(status)

    async def _get_text(self, path: str) -> str:
        value = (await self.get(path)).get("value")
        if not isinstance(value, str):
            raise Km200ResponseError(f"No text value for {path}")
        return value

    async def _get(self, path: str) -> dict[str, Any]:
        status, body = await self._request("GET", path)
        if status != HTTPStatus.OK:
            raise _error(status)
        return decrypt(self._key, body)

    async def _request(
        self, method: str, path: str, body: bytes | None = None
    ) -> tuple[int, bytes]:
        headers = {
            "Host": self._address,
            # The gateway selects the controller's key by this agent.
            "User-Agent": "BoschSHClient",
            "Accept-Encoding": "gzip,deflate",
        }
        if body is not None:
            headers["Content-Type"] = "application/json"
        async with self._lock:
            try:
                async with self._session.request(
                    method,
                    f"http://{self._address}{path}",
                    data=body,
                    headers=headers,
                    skip_auto_headers=("Accept",),
                    timeout=TIMEOUT,
                ) as response:
                    return response.status, await response.read()
            except (ClientError, TimeoutError) as err:
                raise Km200ConnectionError(type(err).__name__) from err


def _error(status: int) -> Km200Error:
    if status in (HTTPStatus.UNAUTHORIZED, HTTPStatus.FORBIDDEN):
        return Km200AuthenticationError(f"Status {status}")
    # The gateway is locked for a moment while it talks to another client.
    if status == HTTPStatus.LOCKED or status >= HTTPStatus.INTERNAL_SERVER_ERROR:
        return Km200ConnectionError(f"Status {status}")
    return Km200ResponseError(f"Status {status}")
