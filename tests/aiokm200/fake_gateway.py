"""A gateway with a heat pump behind it, served over real HTTP."""

import asyncio
from collections.abc import Awaitable, Callable

from aiohttp import web

from custom_components.km200_pv.aiokm200.crypto import decrypt, encrypt

DEVICE_PASSWORD = "aaaa-bbbb-cccc-dddd"
CONSTANT = bytes(range(32))
PAIRING_PASSWORD = "Abcdefgh12345678"
EXPIRY = 246
NO_RELEASE = 0xFFFF


class Clock:
    """A clock the tests move by hand."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class FakeGateway:
    """Answer like the real gateway, including its known oddities."""

    def __init__(self, key: bytes, clock: Clock) -> None:
        self.key = key
        self.clock = clock
        self.pairing_key: bytes | None = None
        self.demand = 0
        self.power = 0
        self.activity = 0
        self.release = NO_RELEASE
        self.release_time = 0.0
        self.resources = {
            "/gateway/uuid": "123456789",
            "/gateway/versionHardware": "iCom_Low_NSC_v1",
            "/gateway/versionFirmware": "04.08.03",
        }
        self.system = [{"Tok": "8", "Id": "172", "Ver": "01.20", "No": "1"}]
        self.requests: list[web.Request] = []
        self.writes: list[int] = []
        self.failures: list[int | bytes | str] = []
        self.on_request: Callable[[web.Request], Awaitable[None]] | None = None

    def app(self) -> web.Application:
        app = web.Application()
        app.router.add_route("*", "/{path:.*}", self._handle)
        return app

    def write_as_other(self, value: int) -> None:
        """Another controller writes a release."""
        self.release, self.release_time = value, self.clock()

    @property
    def current_release(self) -> int:
        if self.clock() - self.release_time > EXPIRY:
            self.release = NO_RELEASE
        return self.release

    def _registers(self) -> dict[str, tuple[int, int]]:
        release = self.current_release
        has_controller = release != NO_RELEASE
        state = 0 if not has_controller else 1 if release == 0 else 3
        return {
            "0804ac0001": (state, 1),
            "08048d0701": (self.activity, 1),
            # Without a controller the heat pump reports no demand.
            "0804aa0002": (self.power, 2),
            "0804aa0a02": (self.demand if has_controller else 0, 2),
            "0804a70002": (release, 2),
        }

    async def _handle(self, request: web.Request) -> web.Response:
        self.requests.append(request)
        if self.on_request:
            await self.on_request(request)
        failure = self.failures.pop(0) if self.failures else None
        if failure == "drop":
            assert request.transport is not None
            request.transport.close()
            await asyncio.sleep(0)
        if isinstance(failure, int):
            return web.Response(status=failure)
        if isinstance(failure, bytes):
            return web.Response(body=failure)
        if request.method == "PUT":
            return await self._put(request)
        if request.path == "/system/info":
            return self._answer({"values": self.system})
        if request.path in self.resources:
            return self._answer({"value": self.resources[request.path]})
        if data := request.query.get("emsData"):
            value, size = self._registers()[data]
            text = f"04{data.upper()}{value:0{2 * size}X}"
            return self._answer({"value": failure or text})
        return web.Response(status=404)

    def _answer(self, content: dict[str, object]) -> web.Response:
        # The real gateway puts an empty line in front of the text.
        return web.Response(body=b"\r\n" + encrypt(self.key, content))

    async def _put(self, request: web.Request) -> web.Response:
        body = await request.read()
        if request.path == "/gateway/boschSHPassword":
            assert self.pairing_key is not None
            self.resources["password"] = decrypt(self.pairing_key, body)["value"]
            return web.Response(status=204)
        value = decrypt(self.key, body)["value"]
        assert value.startswith("0804a700")
        assert value.endswith("0000")
        self.release = int(value[8:12], 16)
        self.release_time = self.clock()
        self.writes.append(self.release)
        return web.Response(status=204)
