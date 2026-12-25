"""Fixtures for the integration tests."""

from collections.abc import Generator
from typing import Any
from unittest.mock import AsyncMock, create_autospec, patch

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.km200_pv.aiokm200 import Km200Client, SystemInfo
from custom_components.km200_pv.const import (
    CONF_CONTROL,
    CONF_KEY,
    CONF_SURPLUS_SENSOR,
    DOMAIN,
)
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant

from . import GATEWAY_ID, HOST, KEY, SURPLUS, set_surplus


@pytest.fixture
def system_info() -> SystemInfo:
    """Return a tested system."""
    return SystemInfo(GATEWAY_ID, "iCom_Low_NSC_v1", "04.08.03", "172", "01.20")


@pytest.fixture
def registers() -> dict[tuple[int, int], int]:
    """Return the values of the heat pump by type and offset."""
    return {
        (0x04AC, 0): 1,
        (0x048D, 7): 1,
        (0x04AA, 0): 800,
        (0x04AA, 10): 1200,
        (0x04A7, 0): 0,
    }


@pytest.fixture
def mock_client(
    system_info: SystemInfo, registers: dict[tuple[int, int], int]
) -> Generator[AsyncMock]:
    """Mock the client in the coordinator and in the config flow."""
    client = create_autospec(Km200Client, instance=True)
    client.get_system_info.return_value = system_info
    client.get_gateway_id.return_value = system_info.gateway_id
    client.read.side_effect = lambda register: registers[
        (register.type_id, register.offset)
    ]
    with (
        patch(
            "custom_components.km200_pv.coordinator.Km200Client", return_value=client
        ),
        patch(
            "custom_components.km200_pv.config_flow.Km200Client", return_value=client
        ) as factory,
    ):
        client.factory = factory
        yield client


@pytest.fixture
def options() -> dict[str, Any]:
    """Return the options of the config entry."""
    return {CONF_SURPLUS_SENSOR: SURPLUS, CONF_CONTROL: False}


@pytest.fixture
def mock_config_entry(options: dict[str, Any]) -> MockConfigEntry:
    """Return a config entry."""
    return MockConfigEntry(
        domain=DOMAIN,
        title="KM200",
        unique_id=GATEWAY_ID,
        data={CONF_HOST: HOST, CONF_KEY: KEY},
        options=options,
    )


@pytest.fixture
async def init_integration(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    mock_config_entry: MockConfigEntry,
    mock_client: AsyncMock,
) -> MockConfigEntry:
    """Set up the integration; the clock has to stand still before."""
    set_surplus(hass)
    mock_config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    return mock_config_entry
