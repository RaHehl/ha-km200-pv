"""Switch for the PV Surplus for KM200 integration."""

from typing import Any, override

from homeassistant.components.switch import SwitchEntity, SwitchEntityDescription
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .aiokm200 import Km200Error, UnsupportedHeatPumpError
from .const import DOMAIN
from .coordinator import Km200ConfigEntry
from .entity import Km200Entity

PARALLEL_UPDATES = 1

SWITCH = SwitchEntityDescription(
    key="energy_management", translation_key="energy_management"
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: Km200ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the switch."""
    async_add_entities([Km200Switch(entry.runtime_data, SWITCH)])


class Km200Switch(Km200Entity, SwitchEntity):
    """Hand the controller role over to Home Assistant."""

    @property
    @override
    def available(self) -> bool:
        """The role is kept here, so it can be given up without the gateway."""
        return True

    @property
    @override
    def is_on(self) -> bool:
        """Return if Home Assistant is or wants to become the controller."""
        return self.coordinator.is_controlling

    @override
    async def async_turn_on(self, **kwargs: Any) -> None:
        """Take the controller role."""
        try:
            self.coordinator.async_start_control()
        except UnsupportedHeatPumpError as err:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="unsupported_heat_pump"
            ) from err
        self.async_write_ha_state()

    @override
    async def async_turn_off(self, **kwargs: Any) -> None:
        """Give up the controller role."""
        try:
            await self.coordinator.async_stop_control()
        except (Km200Error, TimeoutError) as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="release_not_withdrawn"
            ) from err
        finally:
            self.async_write_ha_state()
