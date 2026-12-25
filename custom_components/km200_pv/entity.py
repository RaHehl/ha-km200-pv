"""Base entity for the PV Surplus for KM200 integration."""

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import EntityDescription
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import Km200Coordinator


class Km200Entity(CoordinatorEntity[Km200Coordinator]):
    """An entity of the heat pump."""

    _attr_has_entity_name = True

    def __init__(
        self, coordinator: Km200Coordinator, description: EntityDescription
    ) -> None:
        """Initialize the entity."""
        super().__init__(coordinator)
        self.entity_description = description
        info = coordinator.info
        self._attr_unique_id = f"{info.gateway_id}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, info.gateway_id)},
            translation_key="heat_pump",
            model=f"ID {info.heat_pump_id}",
            sw_version=info.heat_pump_firmware,
        )
