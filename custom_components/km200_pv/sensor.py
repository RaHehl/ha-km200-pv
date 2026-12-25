"""Sensors for the PV Surplus for KM200 integration."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import override

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import EntityCategory, UnitOfPower
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .aiokm200 import Activity, ControllerStatus, Phase
from .coordinator import Km200ConfigEntry
from .entity import Km200Entity

PARALLEL_UPDATES = 0


def _activity_name(activity: Activity) -> str | None:
    return None if activity is Activity.UNKNOWN else activity.name.lower()


@dataclass(frozen=True, kw_only=True)
class Km200SensorDescription(SensorEntityDescription):
    """Description of a sensor."""

    value_fn: Callable[[ControllerStatus], float | str | None]


@dataclass(frozen=True, kw_only=True)
class Km200PowerDescription(Km200SensorDescription):
    """Description of a power sensor."""

    device_class: SensorDeviceClass = SensorDeviceClass.POWER
    native_unit_of_measurement: str = UnitOfPower.WATT
    state_class: SensorStateClass = SensorStateClass.MEASUREMENT
    suggested_display_precision: int = 0


SENSORS: tuple[Km200SensorDescription, ...] = (
    Km200PowerDescription(
        key="power",
        value_fn=lambda status: status.heat_pump.power,
    ),
    Km200PowerDescription(
        key="requested_power",
        translation_key="requested_power",
        value_fn=lambda status: status.demand,
    ),
    Km200PowerDescription(
        key="released_power",
        translation_key="released_power",
        value_fn=lambda status: status.release,
    ),
    Km200PowerDescription(
        key="available_power",
        translation_key="available_power",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda status: status.available,
    ),
    Km200SensorDescription(
        key="activity",
        translation_key="activity",
        device_class=SensorDeviceClass.ENUM,
        options=[a.name.lower() for a in Activity if a is not Activity.UNKNOWN],
        value_fn=lambda status: _activity_name(status.heat_pump.activity),
    ),
    Km200SensorDescription(
        key="phase",
        translation_key="phase",
        device_class=SensorDeviceClass.ENUM,
        entity_category=EntityCategory.DIAGNOSTIC,
        options=list(Phase),
        value_fn=lambda status: status.phase,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: Km200ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the sensors."""
    async_add_entities(
        Km200Sensor(entry.runtime_data, description) for description in SENSORS
    )


class Km200Sensor(Km200Entity, SensorEntity):
    """A value of the heat pump or the controller."""

    entity_description: Km200SensorDescription

    @property
    @override
    def native_value(self) -> float | str | None:
        """Return the value."""
        return self.entity_description.value_fn(self.coordinator.data)
