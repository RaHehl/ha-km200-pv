"""Binary sensors for the PV Surplus for KM200 integration."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import override

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .aiokm200 import Activity, ControllerStatus
from .coordinator import Km200ConfigEntry
from .entity import Km200Entity

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class Km200BinarySensorDescription(BinarySensorEntityDescription):
    """Description of a binary sensor."""

    is_on_fn: Callable[[ControllerStatus], bool]


BINARY_SENSORS = (
    Km200BinarySensorDescription(
        key="fault",
        translation_key="fault",
        device_class=BinarySensorDeviceClass.PROBLEM,
        is_on_fn=lambda status: status.heat_pump.activity is Activity.FAULT,
    ),
    Km200BinarySensorDescription(
        key="controller",
        translation_key="controller",
        device_class=BinarySensorDeviceClass.CONNECTIVITY,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        is_on_fn=lambda status: status.heat_pump.has_controller,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: Km200ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the binary sensors."""
    async_add_entities(
        Km200BinarySensor(entry.runtime_data, description)
        for description in BINARY_SENSORS
    )


class Km200BinarySensor(Km200Entity, BinarySensorEntity):
    """A condition of the heat pump."""

    entity_description: Km200BinarySensorDescription

    @property
    @override
    def is_on(self) -> bool:
        """Return if the condition is met."""
        return self.entity_description.is_on_fn(self.coordinator.data)
