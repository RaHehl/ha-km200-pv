"""Tests for setup, the rhythm and shutdown."""

import asyncio
from dataclasses import replace
from datetime import timedelta
from typing import Any
from unittest.mock import AsyncMock, patch

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed

from custom_components.km200_pv.aiokm200 import (
    Km200AuthenticationError,
    Km200ConnectionError,
    Km200Error,
    Km200ResponseError,
    SystemInfo,
)
from custom_components.km200_pv.const import CONF_CONTROL
from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.const import EVENT_HOMEASSISTANT_STOP, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir

from . import SURPLUS, set_surplus

POWER_ENTITY = "sensor.heat_pump_power"
AVAILABLE_ENTITY = "sensor.heat_pump_available_power"


async def tick(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, count: int = 1
) -> None:
    """Let 30 seconds pass, several times."""
    for _ in range(count):
        freezer.tick(timedelta(seconds=30))
        async_fire_time_changed(hass)
        await hass.async_block_till_done(wait_background_tasks=True)


async def setup_with_control(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Set up an entry whose energy management was on before."""
    set_surplus(hass)
    entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, CONF_CONTROL: True}
    )
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


@pytest.fixture
def free_role(registers: dict[tuple[int, int], int]) -> None:
    """Let no other controller be present."""
    registers |= {(0x04AC, 0): 0, (0x04A7, 0): 0xFFFF}


async def test_load_and_unload(
    hass: HomeAssistant, init_integration: MockConfigEntry, mock_client: AsyncMock
) -> None:
    """Test that observing never writes, not even when it ends."""
    assert init_integration.state is ConfigEntryState.LOADED
    await hass.config_entries.async_unload(init_integration.entry_id)
    assert init_integration.state is ConfigEntryState.NOT_LOADED
    mock_client.write_release.assert_not_called()


@pytest.mark.parametrize(
    ("method", "error", "state", "flows"),
    [
        ("get_system_info", Km200ConnectionError, ConfigEntryState.SETUP_RETRY, 0),
        ("get_system_info", Km200AuthenticationError, ConfigEntryState.SETUP_ERROR, 1),
        ("read", Km200ResponseError, ConfigEntryState.SETUP_RETRY, 0),
        ("read", Km200AuthenticationError, ConfigEntryState.SETUP_ERROR, 1),
    ],
)
async def test_setup_errors(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_client: AsyncMock,
    method: str,
    error: type[Km200Error],
    state: ConfigEntryState,
    flows: int,
) -> None:
    """Test a gateway that is not usable."""
    getattr(mock_client, method).side_effect = error
    mock_config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    assert mock_config_entry.state is state
    assert (
        len(list(mock_config_entry.async_get_active_flows(hass, {SOURCE_REAUTH})))
        == flows
    )


@pytest.mark.usefixtures("init_integration")
async def test_entities_become_unavailable_and_recover(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_client: AsyncMock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Test a gateway that stops answering, first shortly and then for longer."""
    read = mock_client.read.side_effect
    mock_client.read.side_effect = Km200ConnectionError
    await tick(hass, freezer, 4)
    assert hass.states.get(POWER_ENTITY).state == "800"
    await tick(hass, freezer, 3)
    assert hass.states.get(POWER_ENTITY).state == STATE_UNAVAILABLE
    assert caplog.text.count("The gateway does not answer") == 1
    mock_client.read.side_effect = read
    await tick(hass, freezer)
    assert hass.states.get(POWER_ENTITY).state == "800"


@pytest.mark.usefixtures("init_integration")
async def test_available_power(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """Test that the heat pump may use the surplus and what it uses already."""
    for _ in range(6):
        assert hass.states.get(AVAILABLE_ENTITY).state == "unknown"
        await tick(hass, freezer)
    assert float(hass.states.get(AVAILABLE_ENTITY).state) == 5100


@pytest.mark.parametrize("change", ["unavailable", "text", "nan", "unit", "removed"])
@pytest.mark.usefixtures("init_integration")
async def test_no_surplus_with_an_unusable_sensor(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, change: str
) -> None:
    """Test that a single invalid value is enough to have no surplus."""
    changes = {
        "unavailable": lambda: set_surplus(hass, "unavailable"),
        "text": lambda: set_surplus(hass, "much"),
        "nan": lambda: set_surplus(hass, "nan"),
        "unit": lambda: hass.states.async_set(SURPLUS, "4"),
        "removed": lambda: hass.states.async_remove(SURPLUS),
    }
    for _ in range(6):
        await tick(hass, freezer)
    assert hass.states.get(AVAILABLE_ENTITY).state != "unknown"
    changes[change]()
    await tick(hass, freezer)
    assert hass.states.get(AVAILABLE_ENTITY).state == "unknown"


@pytest.mark.usefixtures("init_integration")
async def test_slow_gateway_does_not_delay_measurements(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, mock_client: AsyncMock
) -> None:
    """Test that cycles never overlap while measurements go on."""
    read = mock_client.read.side_effect
    answer = asyncio.Event()

    async def wait(register: Any) -> int:
        await answer.wait()
        return read(register)

    mock_client.read.side_effect = wait
    mock_client.read.reset_mock()
    for _ in range(5):
        freezer.tick(timedelta(seconds=20))
        async_fire_time_changed(hass)
        freezer.tick(timedelta(seconds=10))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
    assert mock_client.read.call_count == 1
    answer.set()
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_failed_unload(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_config_entry: MockConfigEntry,
    mock_client: AsyncMock,
    free_role: None,
) -> None:
    """Test that a release is not withdrawn if the platforms stay loaded."""
    await setup_with_control(hass, mock_config_entry)
    mock_client.write_release.reset_mock()
    with patch.object(
        hass.config_entries, "async_unload_platforms", return_value=False
    ):
        assert not await hass.config_entries.async_unload(mock_config_entry.entry_id)
    mock_client.write_release.assert_not_called()


async def test_release(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_config_entry: MockConfigEntry,
    mock_client: AsyncMock,
    registers: dict[tuple[int, int], int],
    free_role: None,
) -> None:
    """Test the way from a free role to a release and back."""

    def write(watts: int) -> None:
        registers[(0x04AC, 0)] = 1
        registers[(0x04A7, 0)] = watts

    mock_client.write_release.side_effect = write
    await setup_with_control(hass, mock_config_entry)
    await tick(hass, freezer, 9)
    assert {call.args[0] for call in mock_client.write_release.call_args_list} == {0}
    await tick(hass, freezer, 2)
    assert registers[(0x04A7, 0)] == 1450
    assert hass.states.get("sensor.heat_pump_released_power").state == "1450"
    set_surplus(hass, "-9")
    await tick(hass, freezer, 3)
    assert registers[(0x04A7, 0)] == 0


@pytest.mark.usefixtures("free_role")
async def test_controller_role_survives_a_restart(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, mock_client: AsyncMock
) -> None:
    """Test that Home Assistant takes over again and writes zero first."""
    await setup_with_control(hass, mock_config_entry)
    mock_client.write_release.assert_awaited_once_with(0)

    mock_client.write_release.reset_mock()
    hass.bus.async_fire(EVENT_HOMEASSISTANT_STOP)
    await hass.async_block_till_done()
    mock_client.write_release.assert_awaited_once_with(0)


@pytest.mark.usefixtures("free_role")
async def test_stop_with_a_silent_gateway(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, mock_client: AsyncMock
) -> None:
    """Test that unloading works even if the release cannot be withdrawn."""
    await setup_with_control(hass, mock_config_entry)
    mock_client.read.side_effect = Km200ConnectionError
    assert await hass.config_entries.async_unload(mock_config_entry.entry_id)


@pytest.mark.usefixtures("free_role")
async def test_stop_during_a_slow_cycle(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_config_entry: MockConfigEntry,
    mock_client: AsyncMock,
) -> None:
    """Test that unloading does not wait for a cycle that hangs."""
    await setup_with_control(hass, mock_config_entry)
    read = mock_client.read.side_effect

    async def hang(_register: Any) -> None:
        await asyncio.Event().wait()

    mock_client.read.side_effect = hang
    freezer.tick(timedelta(seconds=30))
    async_fire_time_changed(hass)
    await asyncio.sleep(0)
    mock_client.read.side_effect = read
    mock_client.write_release.reset_mock()
    assert await hass.config_entries.async_unload(mock_config_entry.entry_id)
    mock_client.write_release.assert_awaited_once_with(0)


@pytest.mark.parametrize(
    ("change", "is_controlling"),
    [
        ({"gateway_firmware": "99.99.99", "heat_pump_firmware": "99.99"}, True),
        ({"heat_pump_id": "8"}, False),
    ],
)
@pytest.mark.usefixtures("free_role")
async def test_control_after_a_change_of_the_system(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_client: AsyncMock,
    system_info: SystemInfo,
    change: dict[str, str],
    is_controlling: bool,
) -> None:
    """Test that an update changes nothing, but another heat pump does."""
    mock_client.get_system_info.return_value = replace(system_info, **change)
    await setup_with_control(hass, mock_config_entry)
    assert mock_config_entry.state is ConfigEntryState.LOADED
    assert mock_config_entry.options[CONF_CONTROL] is is_controlling
    assert mock_client.write_release.called is is_controlling


async def test_removal_deletes_the_issue(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    issue_registry: ir.IssueRegistry,
    mock_config_entry: MockConfigEntry,
    mock_client: AsyncMock,
) -> None:
    """Test that no repair issue stays behind."""
    await setup_with_control(hass, mock_config_entry)
    await tick(hass, freezer, 12)
    assert issue_registry.issues
    await hass.config_entries.async_remove(mock_config_entry.entry_id)
    assert not issue_registry.issues
