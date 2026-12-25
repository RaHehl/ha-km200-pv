"""Diagnostics for the PV Surplus for KM200 integration."""

from dataclasses import asdict
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant

from .const import CONF_KEY
from .coordinator import Km200ConfigEntry

TO_REDACT = {CONF_HOST, CONF_KEY, "gateway_id"}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: Km200ConfigEntry
) -> dict[str, Any]:
    """Return the diagnostics of a gateway."""
    coordinator = entry.runtime_data
    return async_redact_data(
        {
            "data": dict(entry.data),
            "options": dict(entry.options),
            "system": asdict(coordinator.info),
            "status": asdict(coordinator.data),
        },
        TO_REDACT,
    )
