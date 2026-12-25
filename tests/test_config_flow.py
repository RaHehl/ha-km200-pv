"""Tests for the config flow."""

import asyncio
from collections.abc import Generator
from ipaddress import ip_address
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.km200_pv.aiokm200 import (
    Km200AuthenticationError,
    Km200ConnectionError,
    Km200PairingRefusedError,
    Km200ResponseError,
    SystemInfo,
    derive_key,
)
from custom_components.km200_pv.config_flow import CONF_CONFIRMED, CONF_PAIRING_VALUE
from custom_components.km200_pv.const import (
    CONF_CONTROL,
    CONF_KEY,
    CONF_SURPLUS_SENSOR,
    DOMAIN,
)
from custom_components.km200_pv.key_store import STORAGE_KEY
from homeassistant.config_entries import SOURCE_USER, SOURCE_ZEROCONF
from homeassistant.const import (
    ATTR_UNIT_OF_MEASUREMENT,
    CONF_HOST,
    CONF_PASSWORD,
    UnitOfPower,
)
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo

from . import GATEWAY_ID, HOST, KEY, SURPLUS, set_surplus

CONSTANT = bytes(32)
DEVICE_PASSWORD = "aaaa-bbbb-cccc-dddd"
PAIR_INPUT = {
    CONF_PASSWORD: DEVICE_PASSWORD,
    CONF_PAIRING_VALUE: CONSTANT.hex(),
    CONF_CONFIRMED: True,
}
SURPLUS_INPUT = {CONF_SURPLUS_SENSOR: SURPLUS}
ZEROCONF = ZeroconfServiceInfo(
    ip_address=ip_address(HOST),
    ip_addresses=[ip_address(HOST)],
    hostname="icom.local.",
    name=f"iCom [gateway_{GATEWAY_ID}]._http._tcp.local.",
    port=80,
    type="_http._tcp.local.",
    properties={},
)

STORED_KEY = {"key": KEY, "host": "192.0.2.99", "pairing_password": None}
OTHER_KEY = {"key": "cd" * 32, "host": HOST, "pairing_password": "Abcdefgh12345678"}

pytestmark = pytest.mark.usefixtures("mock_client")


@pytest.fixture(autouse=True)
def mock_setup_entry() -> Generator[AsyncMock]:
    """Do not set up the created entry."""
    with patch(
        "custom_components.km200_pv.async_setup_entry", return_value=True
    ) as mock:
        yield mock


@pytest.fixture(autouse=True)
def pairing_constant() -> Generator[None]:
    """Use a value of our own."""
    with patch(
        "custom_components.km200_pv.config_flow.is_pairing_constant",
        side_effect=lambda value: value == CONSTANT,
    ):
        yield


@pytest.fixture(autouse=True)
def mock_pair() -> Generator[AsyncMock]:
    """Mock the pairing request."""
    with patch("custom_components.km200_pv.config_flow.pair") as mock:
        yield mock


def store_keys(hass_storage: dict[str, Any], *keys: dict[str, Any]) -> None:
    """Keep keys of an earlier setup."""
    hass_storage[STORAGE_KEY] = {"version": 1, "data": list(keys)}


async def start(hass: HomeAssistant) -> str:
    """Start a flow for the host and return its ID."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["step_id"] == "user"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: f" {HOST} "}
    )
    assert result["type"] is FlowResultType.MENU
    return result["flow_id"]


async def choose(hass: HomeAssistant, flow_id: str, option: str) -> dict[str, Any]:
    """Choose a menu option."""
    return await hass.config_entries.flow.async_configure(
        flow_id, {"next_step_id": option}
    )


async def submit_pairing(hass: HomeAssistant, flow_id: str) -> dict[str, Any]:
    """Pair and wait for the result."""
    result = await hass.config_entries.flow.async_configure(flow_id, PAIR_INPUT)
    while result["type"] is FlowResultType.SHOW_PROGRESS:
        await hass.async_block_till_done()
        result = await hass.config_entries.flow.async_configure(flow_id)
    return result


async def finish(hass: HomeAssistant, flow_id: str) -> dict[str, Any]:
    """Select the surplus sensor."""
    set_surplus(hass)
    result = await hass.config_entries.flow.async_configure(flow_id, SURPLUS_INPUT)
    assert result["step_id"] == "confirm_surplus"
    assert result["description_placeholders"] == {"surplus": "4300"}
    result = await choose(hass, flow_id, "finish")
    assert result["type"] is FlowResultType.CREATE_ENTRY
    return result


async def test_recovery_key(hass: HomeAssistant, mock_client: AsyncMock) -> None:
    """Test the setup with an existing key."""
    flow_id = await start(hass)
    result = await choose(hass, flow_id, "key")
    assert result["step_id"] == "key"
    result = await hass.config_entries.flow.async_configure(
        flow_id, {CONF_KEY: f" {KEY.upper()} "}
    )
    assert result["step_id"] == "surplus"
    result = await finish(hass, flow_id)
    assert result["data"] == {CONF_HOST: HOST, CONF_KEY: KEY}
    assert result["options"] == {**SURPLUS_INPUT, CONF_CONTROL: False}
    assert result["result"].unique_id == GATEWAY_ID
    mock_client.write_release.assert_not_called()


@pytest.mark.parametrize(
    ("key", "error", "expected"),
    [
        ("abc", None, {CONF_KEY: "malformed_key"}),
        (KEY, Km200AuthenticationError, {"base": "invalid_key"}),
        (KEY, Km200ConnectionError, {"base": "cannot_connect"}),
        (KEY, Km200ResponseError, {"base": "invalid_answer"}),
    ],
)
async def test_recovery_key_errors(
    hass: HomeAssistant,
    mock_client: AsyncMock,
    key: str,
    error: type[Exception] | None,
    expected: dict[str, str],
) -> None:
    """Test that a wrong key can be corrected."""
    flow_id = await start(hass)
    await choose(hass, flow_id, "key")
    mock_client.get_system_info.side_effect = error
    result = await hass.config_entries.flow.async_configure(flow_id, {CONF_KEY: key})
    assert result["errors"] == expected
    mock_client.get_system_info.side_effect = None
    await hass.config_entries.flow.async_configure(flow_id, {CONF_KEY: KEY})
    await finish(hass, flow_id)


async def test_pairing(hass: HomeAssistant, mock_pair: AsyncMock) -> None:
    """Test the setup with a new key."""
    flow_id = await start(hass)
    await choose(hass, flow_id, "pair")
    result = await submit_pairing(hass, flow_id)
    assert result["step_id"] == "recovery_key"
    password = mock_pair.call_args.args[4]
    key = derive_key(DEVICE_PASSWORD, CONSTANT, password).hex()
    assert result["description_placeholders"] == {"key": key}
    await hass.config_entries.flow.async_configure(flow_id, {})
    result = await finish(hass, flow_id)
    assert result["data"][CONF_KEY] == key


async def test_key_is_stored_before_it_is_sent(
    hass: HomeAssistant, mock_pair: AsyncMock, hass_storage: dict[str, Any]
) -> None:
    """Test that a lost answer cannot lock the user out."""
    stored: dict[str, Any] = {}

    async def remember(*args: Any) -> None:
        stored.update(hass_storage[STORAGE_KEY]["data"][-1], sent=args[4])

    mock_pair.side_effect = remember
    flow_id = await start(hass)
    await choose(hass, flow_id, "pair")
    await submit_pairing(hass, flow_id)
    assert stored["pairing_password"] == stored["sent"]
    assert len(stored["key"]) == 64


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (Km200PairingRefusedError, "pairing_refused"),
        (Km200ConnectionError, "pairing_unanswered"),
        (RuntimeError, "unknown"),
    ],
)
async def test_failed_pairing_is_repeated_with_the_same_password(
    hass: HomeAssistant,
    mock_client: AsyncMock,
    mock_pair: AsyncMock,
    error: type[Exception],
    expected: str,
) -> None:
    """Test that the gateway never sees a second password."""
    flow_id = await start(hass)
    await choose(hass, flow_id, "pair")
    mock_pair.side_effect = error
    mock_client.get_gateway_id.side_effect = Km200AuthenticationError
    result = await submit_pairing(hass, flow_id)
    assert result["step_id"] == "pair"
    assert result["errors"] == {"base": expected}

    mock_pair.side_effect = None
    mock_client.get_gateway_id.side_effect = None
    result = await submit_pairing(hass, flow_id)
    assert result["step_id"] == "recovery_key"
    first, second = (call.args[4] for call in mock_pair.call_args_list)
    assert first == second
    await hass.config_entries.flow.async_configure(flow_id, {})
    await finish(hass, flow_id)


async def test_progress_of_a_slow_gateway(
    hass: HomeAssistant, mock_pair: AsyncMock
) -> None:
    """Test that the request ends even if the dialog is closed."""
    answer = asyncio.Event()
    finished = asyncio.Event()

    async def wait(*_args: Any) -> None:
        await answer.wait()
        finished.set()

    mock_pair.side_effect = wait
    flow_id = await start(hass)
    await choose(hass, flow_id, "pair")
    result = await hass.config_entries.flow.async_configure(flow_id, PAIR_INPUT)
    assert result["type"] is FlowResultType.SHOW_PROGRESS
    assert result["progress_action"] == "pairing"
    while not mock_pair.called:
        await asyncio.sleep(0)
    result = await hass.config_entries.flow.async_configure(flow_id)
    assert result["type"] is FlowResultType.SHOW_PROGRESS
    hass.config_entries.flow.async_abort(flow_id)
    answer.set()
    await hass.async_block_till_done()
    assert finished.is_set()


async def test_lost_answer_of_a_successful_pairing(
    hass: HomeAssistant, mock_pair: AsyncMock
) -> None:
    """Test that the key is tried when the answer is missing."""
    flow_id = await start(hass)
    await choose(hass, flow_id, "pair")
    mock_pair.side_effect = Km200ConnectionError
    result = await submit_pairing(hass, flow_id)
    assert result["step_id"] == "recovery_key"


@pytest.mark.parametrize(
    ("change", "errors"),
    [
        ({CONF_PAIRING_VALUE: "abc"}, {CONF_PAIRING_VALUE: "malformed_value"}),
        ({CONF_PAIRING_VALUE: "ff" * 32}, {CONF_PAIRING_VALUE: "wrong_value"}),
        ({CONF_CONFIRMED: False}, {CONF_CONFIRMED: "not_confirmed"}),
    ],
)
async def test_nothing_is_sent_with_wrong_input(
    hass: HomeAssistant,
    mock_pair: AsyncMock,
    change: dict[str, Any],
    errors: dict[str, str],
) -> None:
    """Test that a typing error cannot cost the only place at the gateway."""
    flow_id = await start(hass)
    await choose(hass, flow_id, "pair")
    result = await hass.config_entries.flow.async_configure(
        flow_id, {**PAIR_INPUT, **change}
    )
    assert result["errors"] == errors
    mock_pair.assert_not_called()

    await submit_pairing(hass, flow_id)
    await hass.config_entries.flow.async_configure(flow_id, {})
    await finish(hass, flow_id)


async def test_stored_key(hass: HomeAssistant, hass_storage: dict[str, Any]) -> None:
    """Test that a key is found again at another address and can be deleted."""
    store_keys(hass_storage, STORED_KEY)
    flow_id = await start(hass)
    result = await choose(hass, flow_id, "use_key")
    assert result["step_id"] == "surplus"
    hass.config_entries.flow.async_abort(flow_id)

    flow_id = await start(hass)
    result = await choose(hass, flow_id, "forget_keys")
    assert result["step_id"] == "connect"
    assert hass_storage[STORAGE_KEY]["data"] == []


async def test_stored_keys_that_do_not_fit(
    hass: HomeAssistant, mock_client: AsyncMock, hass_storage: dict[str, Any]
) -> None:
    """Test that the keys of another gateway stay when those of this one go."""
    other = {**OTHER_KEY, "host": "192.0.2.99"}
    store_keys(hass_storage, other, {**STORED_KEY, "host": HOST})
    mock_client.get_gateway_id.side_effect = Km200AuthenticationError
    flow_id = await start(hass)
    result = await choose(hass, flow_id, "forget_keys")
    assert result["menu_options"] == ["pair", "key"]
    assert hass_storage[STORAGE_KEY]["data"] == [other]


async def test_no_pairing_while_a_stored_key_cannot_be_checked(
    hass: HomeAssistant, mock_client: AsyncMock, hass_storage: dict[str, Any]
) -> None:
    """Test that a silent gateway does not lead to a second pairing."""
    store_keys(hass_storage, STORED_KEY)
    mock_client.get_gateway_id.side_effect = Km200ConnectionError
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    flow_id = result["flow_id"]
    for user_input in ({CONF_HOST: HOST}, {}):
        result = await hass.config_entries.flow.async_configure(flow_id, user_input)
        assert result["step_id"] == "no_answer"
    mock_client.get_gateway_id.side_effect = None
    result = await hass.config_entries.flow.async_configure(flow_id, {})
    assert result["step_id"] == "stored_key"
    await choose(hass, flow_id, "use_key")
    await finish(hass, flow_id)


async def test_pairing_keeps_all_older_keys(
    hass: HomeAssistant,
    mock_client: AsyncMock,
    mock_pair: AsyncMock,
    hass_storage: dict[str, Any],
) -> None:
    """Test that a refused pairing cannot cost a working key."""
    store_keys(hass_storage, STORED_KEY)
    mock_client.get_gateway_id.side_effect = Km200AuthenticationError
    mock_pair.side_effect = Km200PairingRefusedError
    flow_id = await start(hass)
    await choose(hass, flow_id, "pair")
    result = await submit_pairing(hass, flow_id)
    assert result["errors"] == {"base": "pairing_refused"}
    keys = hass_storage[STORAGE_KEY]["data"]
    assert len(keys) == 2
    assert keys[0] == STORED_KEY


async def test_password_is_used_again_under_another_address(
    hass: HomeAssistant, mock_client: AsyncMock, mock_pair: AsyncMock
) -> None:
    """Test a lost answer, followed by a new dialog with another address."""
    mock_pair.side_effect = Km200ConnectionError
    mock_client.get_gateway_id.side_effect = Km200AuthenticationError
    for host in ("icom.local", HOST):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_USER}
        )
        flow_id = result["flow_id"]
        await hass.config_entries.flow.async_configure(flow_id, {CONF_HOST: host})
        await choose(hass, flow_id, "pair")
        await submit_pairing(hass, flow_id)
        hass.config_entries.flow.async_abort(flow_id)
    first, second = (call.args[4] for call in mock_pair.call_args_list)
    assert first == second


async def test_nothing_is_sent_when_the_key_cannot_be_stored(
    hass: HomeAssistant, mock_pair: AsyncMock
) -> None:
    """Test a full disk."""
    flow_id = await start(hass)
    await choose(hass, flow_id, "pair")
    with patch("homeassistant.helpers.storage.Store.async_save"):
        result = await submit_pairing(hass, flow_id)
    assert result["errors"] == {"base": "key_not_stored"}
    mock_pair.assert_not_called()

    flow_id = await start(hass)
    await choose(hass, flow_id, "key")
    with patch("homeassistant.helpers.storage.Store.async_save"):
        result = await hass.config_entries.flow.async_configure(
            flow_id, {CONF_KEY: KEY}
        )
    assert result["errors"] == {"base": "key_not_stored"}


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (Km200ConnectionError, {"errors": {"base": "cannot_connect"}}),
        (Km200ResponseError, {"reason": "not_supported"}),
    ],
)
async def test_key_is_shown_before_the_gateway_is_checked(
    hass: HomeAssistant,
    mock_client: AsyncMock,
    error: type[Exception],
    expected: dict[str, Any],
) -> None:
    """Test a paired gateway that is not usable."""
    mock_client.get_system_info.side_effect = error
    flow_id = await start(hass)
    await choose(hass, flow_id, "pair")
    result = await submit_pairing(hass, flow_id)
    assert result["step_id"] == "recovery_key"
    result = await hass.config_entries.flow.async_configure(flow_id, {})
    assert expected.items() <= result.items()


async def test_surplus_sensor_without_value(hass: HomeAssistant) -> None:
    """Test that an unusable sensor is rejected."""
    flow_id = await start(hass)
    await choose(hass, flow_id, "key")
    await hass.config_entries.flow.async_configure(flow_id, {CONF_KEY: KEY})
    set_surplus(hass, "unavailable")
    result = await hass.config_entries.flow.async_configure(flow_id, SURPLUS_INPUT)
    assert result["errors"] == {CONF_SURPLUS_SENSOR: "no_value"}
    set_surplus(hass)
    await hass.config_entries.flow.async_configure(flow_id, SURPLUS_INPUT)
    result = await choose(hass, flow_id, "surplus")
    assert result["step_id"] == "surplus"
    await finish(hass, flow_id)


async def test_discovery(hass: HomeAssistant) -> None:
    """Test a gateway found in the network."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_ZEROCONF}, data=ZEROCONF
    )
    assert result["type"] is FlowResultType.MENU
    flow_id = result["flow_id"]
    await choose(hass, flow_id, "key")
    await hass.config_entries.flow.async_configure(flow_id, {CONF_KEY: KEY})
    await finish(hass, flow_id)


async def test_discovery_updates_the_address(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry
) -> None:
    """Test a known gateway with a new address."""
    mock_config_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        mock_config_entry, data={CONF_HOST: "192.0.2.99", CONF_KEY: KEY}
    )
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_ZEROCONF}, data=ZEROCONF
    )
    assert result["reason"] == "already_configured"
    assert mock_config_entry.data[CONF_HOST] == HOST


async def test_discovery_with_ipv6(hass: HomeAssistant) -> None:
    """Test that an IPv6 address is not used."""
    address = ip_address("2001:db8::1")
    info = ZeroconfServiceInfo(
        ip_address=address,
        ip_addresses=[address],
        hostname=ZEROCONF.hostname,
        name=ZEROCONF.name,
        port=80,
        type=ZEROCONF.type,
        properties={},
    )
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_ZEROCONF}, data=info
    )
    assert result["reason"] == "not_ipv4_address"


async def test_already_configured(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry
) -> None:
    """Test that a gateway is only added once."""
    mock_config_entry.add_to_hass(hass)
    flow_id = await start(hass)
    await choose(hass, flow_id, "key")
    result = await hass.config_entries.flow.async_configure(flow_id, {CONF_KEY: KEY})
    assert result["reason"] == "already_configured"


@pytest.mark.parametrize(
    ("gateway_id", "reason", "key"),
    [
        (GATEWAY_ID, "reauth_successful", "cd" * 32),
        ("987654321", "wrong_gateway", KEY),
    ],
)
async def test_reauth(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_client: AsyncMock,
    gateway_id: str,
    reason: str,
    key: str,
) -> None:
    """Test a new key for an existing entry."""
    mock_config_entry.add_to_hass(hass)
    result = await mock_config_entry.start_reauth_flow(hass)
    assert result["step_id"] == "reauth_confirm"
    await hass.config_entries.flow.async_configure(result["flow_id"], {})
    await choose(hass, result["flow_id"], "key")
    mock_client.get_system_info.return_value = SystemInfo(gateway_id, "", "", "", "")
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_KEY: "cd" * 32}
    )
    assert result["reason"] == reason
    assert mock_config_entry.data[CONF_KEY] == key


async def test_reconfigure(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, mock_client: AsyncMock
) -> None:
    """Test a new address, first unreachable, then right."""
    mock_config_entry.add_to_hass(hass)
    result = await mock_config_entry.start_reconfigure_flow(hass)
    mock_client.get_system_info.side_effect = Km200ConnectionError
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: "192.0.2.20"}
    )
    assert result["errors"] == {"base": "cannot_connect"}
    mock_client.get_system_info.side_effect = None
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: "192.0.2.20"}
    )
    assert result["reason"] == "reconfigure_successful"
    assert mock_config_entry.data == {CONF_HOST: "192.0.2.20", CONF_KEY: KEY}


async def test_options(hass: HomeAssistant, init_integration: MockConfigEntry) -> None:
    """Test another surplus sensor; the controller role stays as it is."""
    result = await hass.config_entries.options.async_init(init_integration.entry_id)
    flow_id = result["flow_id"]
    other = {CONF_SURPLUS_SENSOR: "sensor.other"}
    result = await hass.config_entries.options.async_configure(flow_id, other)
    assert result["errors"] == {CONF_SURPLUS_SENSOR: "no_value"}
    hass.states.async_set(
        "sensor.other", "-250", {ATTR_UNIT_OF_MEASUREMENT: UnitOfPower.WATT}
    )
    result = await hass.config_entries.options.async_configure(flow_id, other)
    assert result["step_id"] == "confirm_surplus"
    assert result["description_placeholders"] == {"surplus": "-250"}
    result = await hass.config_entries.options.async_configure(
        flow_id, {"next_step_id": "finish"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {**other, CONF_CONTROL: False}
