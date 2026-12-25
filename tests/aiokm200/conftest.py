"""Fixtures for the library tests."""

from collections.abc import AsyncGenerator

from aiohttp import ClientSession
from aiohttp.test_utils import TestServer
import pytest

from custom_components.km200_pv.aiokm200 import (
    Km200Client,
    SurplusController,
    SystemInfo,
    derive_key,
)

from .fake_gateway import (
    CONSTANT,
    DEVICE_PASSWORD,
    PAIRING_PASSWORD,
    Clock,
    FakeGateway,
)


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def key() -> bytes:
    return derive_key(DEVICE_PASSWORD, CONSTANT, PAIRING_PASSWORD)


@pytest.fixture
def gateway(key: bytes, clock: Clock) -> FakeGateway:
    return FakeGateway(key, clock)


@pytest.fixture
async def server(
    gateway: FakeGateway, socket_enabled: None
) -> AsyncGenerator[TestServer]:
    server = TestServer(gateway.app())
    async with server:
        yield server


@pytest.fixture
async def session(socket_enabled: None) -> AsyncGenerator[ClientSession]:
    async with ClientSession() as session:
        yield session


@pytest.fixture
def client(server: TestServer, session: ClientSession, key: bytes) -> Km200Client:
    assert server.port
    return Km200Client(session, "127.0.0.1", key, server.port)


@pytest.fixture
def info() -> SystemInfo:
    return SystemInfo("123456789", "iCom_Low_NSC_v1", "04.08.03", "172", "01.20")


@pytest.fixture
def controller(client: Km200Client, clock: Clock) -> SurplusController:
    return SurplusController(client, clock)
