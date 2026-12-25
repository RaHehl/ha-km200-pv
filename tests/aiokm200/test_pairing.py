"""Tests for pairing."""

from aiohttp import ClientSession
from aiohttp.test_utils import TestServer
import pytest

from custom_components.km200_pv.aiokm200 import (
    Km200ConnectionError,
    Km200PairingRefusedError,
    derive_key,
    generate_password,
    is_pairing_constant,
    pair,
)

from .fake_gateway import CONSTANT, DEVICE_PASSWORD, PAIRING_PASSWORD, FakeGateway


async def send(session: ClientSession, server: TestServer) -> None:
    assert server.port
    await pair(
        session, "127.0.0.1", DEVICE_PASSWORD, CONSTANT, PAIRING_PASSWORD, server.port
    )


def test_password_format() -> None:
    passwords = {generate_password() for _ in range(50)}
    assert len(passwords) == 50
    assert all(len(p) == 16 and p.isalnum() and p.isascii() for p in passwords)


def test_wrong_pairing_constant() -> None:
    assert not is_pairing_constant(CONSTANT)


async def test_password_is_sent_with_the_pairing_key(
    session: ClientSession, server: TestServer, gateway: FakeGateway
) -> None:
    gateway.pairing_key = derive_key(DEVICE_PASSWORD, CONSTANT, "")
    await send(session, server)
    assert gateway.resources["password"] == PAIRING_PASSWORD


@pytest.mark.parametrize("status", [400, 403])
async def test_refused(
    session: ClientSession, server: TestServer, gateway: FakeGateway, status: int
) -> None:
    gateway.failures = [status]
    with pytest.raises(Km200PairingRefusedError):
        await send(session, server)


async def test_unknown_result(
    session: ClientSession, server: TestServer, gateway: FakeGateway
) -> None:
    gateway.failures = [500]
    with pytest.raises(Km200ConnectionError):
        await send(session, server)
