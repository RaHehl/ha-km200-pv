"""Tests for the HTTP client and the encryption."""

import base64
from unittest.mock import patch

import pytest

from custom_components.km200_pv.aiokm200 import (
    Km200AuthenticationError,
    Km200Client,
    Km200ConnectionError,
    Km200ResponseError,
    SystemInfo,
    crypto,
)
from custom_components.km200_pv.aiokm200.exceptions import Km200DecryptionError
from custom_components.km200_pv.aiokm200.models import DEMAND, POWER, RELEASE

from .fake_gateway import CONSTANT, FakeGateway


def test_key_ignores_dashes_and_spaces() -> None:
    assert crypto.derive_key("ab-cd ", CONSTANT, "x") == crypto.derive_key(
        "abcd", CONSTANT, "x"
    )


def test_request_body_is_compact_and_padded_with_zeros(key: bytes) -> None:
    body = crypto.encrypt(key, {"value": "0804a70000000000"})
    assert len(base64.b64decode(body)) == 32
    assert crypto.decrypt(key, body) == {"value": "0804a70000000000"}


@pytest.mark.parametrize(
    "body",
    [b"", b"no base64!", base64.b64encode(b"short"), base64.b64encode(bytes(16))],
)
def test_undecodable_answers(key: bytes, body: bytes) -> None:
    with pytest.raises(Km200DecryptionError):
        crypto.decrypt(key, body)


def test_nested_answer(key: bytes) -> None:
    with (
        patch("json.dumps", return_value="[" * 100_000),
        pytest.raises(Km200DecryptionError),
    ):
        crypto.decrypt(key, crypto.encrypt(key, {}))


def test_empty_line_in_front_of_an_answer(key: bytes) -> None:
    body = crypto.encrypt(key, {"value": "1"})
    assert crypto.decrypt(key, b"\r\n" + body) == {"value": "1"}


def test_answer_must_be_an_object(key: bytes) -> None:
    body = crypto.encrypt(key, [1])  # type: ignore[arg-type]
    with pytest.raises(Km200DecryptionError):
        crypto.decrypt(key, body)


async def test_requests_as_the_gateway_expects_them(
    client: Km200Client, gateway: FakeGateway
) -> None:
    await client.read(POWER)
    await client.write_release(1234)
    get, put = gateway.requests
    assert get.path_qs == "/system/busReq?emsData=0804aa0002"
    assert put.path_qs == "/system/busReq"
    for request in (get, put):
        assert request.headers["User-Agent"] == "BoschSHClient"
        assert request.headers["Host"].startswith("127.0.0.1:")
        assert request.headers["Accept-Encoding"] == "gzip,deflate"
        assert "Accept" not in request.headers
    assert put.headers["Content-Type"] == "application/json"
    assert gateway.writes == [1234]


async def test_system_info(
    client: Km200Client, gateway: FakeGateway, info: SystemInfo
) -> None:
    assert await client.get_system_info() == info
    assert info.is_supported
    gateway.system = [{"Tok": "16", "Id": "158", "Ver": "1", "No": "1"}]
    with pytest.raises(Km200ResponseError):
        await client.get_system_info()


@pytest.mark.parametrize("failure", [500, 423, "drop", b"garbage"])
async def test_a_failed_read_is_repeated_once(
    client: Km200Client, gateway: FakeGateway, failure: int | bytes | str
) -> None:
    gateway.power = 777
    gateway.failures = [failure]
    assert await client.read(POWER) == 777
    assert len(gateway.requests) == 2


@pytest.mark.parametrize(
    ("failures", "error"),
    [
        ([500, 500], Km200ConnectionError),
        ([423, 423], Km200ConnectionError),
        (["drop"] * 4, Km200ConnectionError),  # aiohttp repeats each request once
        ([b"garbage", b"garbage"], Km200AuthenticationError),
        ([403], Km200AuthenticationError),
        ([404], Km200ResponseError),
    ],
)
async def test_read_errors(
    client: Km200Client,
    gateway: FakeGateway,
    failures: list[int | bytes | str],
    error: type[Exception],
) -> None:
    gateway.failures = failures
    with pytest.raises(error):
        await client.read(POWER)
    assert not gateway.failures


@pytest.mark.parametrize(
    "answer",
    [
        "040804AA0A020123",  # another register
        "040804AA000201",  # too short
        "040804AA00020xF1",  # no number
    ],
)
async def test_implausible_answers(
    client: Km200Client, gateway: FakeGateway, answer: str
) -> None:
    gateway.failures = [answer]
    with pytest.raises(Km200ResponseError):
        await client.read(POWER)


async def test_answer_without_text(client: Km200Client, gateway: FakeGateway) -> None:
    gateway.resources["/gateway/uuid"] = 1  # type: ignore[assignment]
    with pytest.raises(Km200ResponseError):
        await client.get_system_info()


async def test_expired_release_is_readable(client: Km200Client) -> None:
    assert await client.read(RELEASE) == 0xFFFF
    assert await client.read(DEMAND) == 0


@pytest.mark.parametrize("status", [500, 404, 403])
async def test_a_failed_write_is_not_repeated(
    client: Km200Client, gateway: FakeGateway, status: int
) -> None:
    gateway.failures = [status]
    with pytest.raises(
        (Km200ConnectionError, Km200ResponseError, Km200AuthenticationError)
    ):
        await client.write_release(0)
    assert len(gateway.requests) == 1


async def test_a_dropped_write_only_repeats_the_same_value(
    client: Km200Client, gateway: FakeGateway
) -> None:
    gateway.failures = ["drop"]
    await client.write_release(555)
    assert gateway.writes == [555]


@pytest.mark.parametrize("watts", [-1, 4001])
async def test_release_range(client: Km200Client, watts: int) -> None:
    with pytest.raises(ValueError, match=str(watts)):
        await client.write_release(watts)
