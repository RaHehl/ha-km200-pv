"""Tests for the entities and diagnostics."""

from unittest.mock import AsyncMock, patch

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import MockConfigEntry, snapshot_platform
from pytest_homeassistant.components.diagnostics import get_diagnostics_for_config_entry
from pytest_homeassistant.typing import ClientSessionGenerator
from syrupy.assertion import SnapshotAssertion

from custom_components.km200_pv.aiokm200 import Km200ConnectionError, SystemInfo
from custom_components.km200_pv.const import CONF_CONTROL, DOMAIN
from homeassistant.components.switch import DOMAIN as SWITCH_DOMAIN
from homeassistant.const import (
    ATTR_ENTITY_ID,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    STATE_OFF,
    STATE_ON,
    Platform,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import (
    device_registry as dr,
    entity_registry as er,
    issue_registry as ir,
)

from . import GATEWAY_ID, HOST, KEY, set_surplus
from .test_init import tick

SWITCH = "switch.heat_pump_energy_management"
PHASE = "sensor.heat_pump_controller_role"


async def turn(hass: HomeAssistant, service: str) -> None:
    """Use the switch."""
    await hass.services.async_call(
        SWITCH_DOMAIN, service, {ATTR_ENTITY_ID: SWITCH}, blocking=True
    )


@pytest.mark.parametrize(
    "platform", [Platform.BINARY_SENSOR, Platform.SENSOR, Platform.SWITCH]
)
@pytest.mark.usefixtures("entity_registry_enabled_by_default", "mock_client")
async def test_entities(
    hass: HomeAssistant,
    entity_registry: er.EntityRegistry,
    mock_config_entry: MockConfigEntry,
    snapshot: SnapshotAssertion,
    platform: Platform,
) -> None:
    """Test all entities of a platform."""
    set_surplus(hass)
    mock_config_entry.add_to_hass(hass)
    with patch("custom_components.km200_pv.PLATFORMS", [platform]):
        await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()
    await snapshot_platform(hass, entity_registry, snapshot, mock_config_entry.entry_id)


async def test_device(
    device_registry: dr.DeviceRegistry,
    init_integration: MockConfigEntry,
    snapshot: SnapshotAssertion,
) -> None:
    """Test the device."""
    device = device_registry.async_get_device_by_identifier(
        (DOMAIN, GATEWAY_ID), init_integration.entry_id
    )
    assert device == snapshot


async def test_diagnostics(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    init_integration: MockConfigEntry,
    snapshot: SnapshotAssertion,
) -> None:
    """Test that diagnostics contain nothing private."""
    result = await get_diagnostics_for_config_entry(hass, hass_client, init_integration)
    assert result == snapshot
    for secret in (GATEWAY_ID, HOST, KEY):
        assert secret not in str(result)


async def test_switch(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: MockConfigEntry,
    mock_client: AsyncMock,
    registers: dict[tuple[int, int], int],
) -> None:
    """Test taking and giving up the controller role."""
    registers |= {(0x04AC, 0): 0, (0x04A7, 0): 0xFFFF}
    await turn(hass, SERVICE_TURN_ON)
    assert hass.states.get(SWITCH).state == STATE_ON
    assert init_integration.options[CONF_CONTROL]
    await tick(hass, freezer)
    assert hass.states.get(PHASE).state == "preparing"
    mock_client.write_release.assert_awaited_once_with(0)

    await turn(hass, SERVICE_TURN_OFF)
    assert hass.states.get(SWITCH).state == STATE_OFF
    assert not init_integration.options[CONF_CONTROL]
    assert mock_client.write_release.await_count == 2
    await tick(hass, freezer, 3)
    assert mock_client.write_release.await_count == 2


async def test_switch_with_another_controller(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    init_integration: MockConfigEntry,
    issue_registry: ir.IssueRegistry,
    mock_client: AsyncMock,
) -> None:
    """Test that the role is not taken from another controller."""
    issue_id = f"other_controller_{init_integration.entry_id}"
    await turn(hass, SERVICE_TURN_ON)
    await tick(hass, freezer, 12)
    assert hass.states.get(SWITCH).state == STATE_OFF
    assert hass.states.get(PHASE).state == "displaced"
    assert issue_registry.async_get_issue(DOMAIN, issue_id)
    mock_client.write_release.assert_not_called()

    await turn(hass, SERVICE_TURN_ON)
    assert not issue_registry.async_get_issue(DOMAIN, issue_id)


async def test_unsupported_heat_pump(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, mock_client: AsyncMock
) -> None:
    """Test that a heat pump of another kind is only observed."""
    mock_client.get_system_info.return_value = SystemInfo(
        GATEWAY_ID, "iCom_Low_NSC_v1", "04.08.03", "999", "01.20"
    )
    mock_config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    with pytest.raises(ServiceValidationError):
        await turn(hass, SERVICE_TURN_ON)
    assert hass.states.get(SWITCH).state == STATE_OFF


@pytest.mark.usefixtures("init_integration")
async def test_unknown_activity(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    registers: dict[tuple[int, int], int],
) -> None:
    """Test a code this version does not know."""
    registers[(0x048D, 7)] = 9
    await tick(hass, freezer)
    assert hass.states.get("sensor.heat_pump_activity").state == "unknown"
    assert hass.states.get("sensor.heat_pump_power").state == "800"


@pytest.mark.usefixtures("init_integration")
async def test_switch_off_with_a_silent_gateway(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_client: AsyncMock,
    registers: dict[tuple[int, int], int],
) -> None:
    """Test that the user learns about a release that stays for a while."""
    registers |= {(0x04AC, 0): 0, (0x04A7, 0): 0xFFFF}
    await turn(hass, SERVICE_TURN_ON)
    await tick(hass, freezer)
    mock_client.read.side_effect = Km200ConnectionError
    await tick(hass, freezer, 5)
    assert hass.states.get(SWITCH).state == STATE_ON
    with pytest.raises(HomeAssistantError):
        await turn(hass, SERVICE_TURN_OFF)
    assert hass.states.get(SWITCH).state == STATE_OFF
