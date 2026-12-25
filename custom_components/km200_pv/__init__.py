"""The PV Surplus for KM200 integration."""

from homeassistant.const import EVENT_HOMEASSISTANT_STOP, Platform
from homeassistant.core import Event, HomeAssistant

from .aiokm200 import Km200Error
from .coordinator import Km200ConfigEntry, Km200Coordinator, async_delete_issue

PLATFORMS = [Platform.BINARY_SENSOR, Platform.SENSOR, Platform.SWITCH]


async def async_setup_entry(hass: HomeAssistant, entry: Km200ConfigEntry) -> None:
    """Set up a gateway."""
    coordinator = Km200Coordinator(hass, entry)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator

    async def async_stop(_event: Event) -> None:
        await _async_stop(coordinator)

    entry.async_on_unload(
        hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, async_stop)
    )
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    coordinator.async_start()


async def async_unload_entry(hass: HomeAssistant, entry: Km200ConfigEntry) -> None:
    """Unload a gateway."""
    await hass.config_entries.async_unload_platforms_or_raise(entry, PLATFORMS)
    await _async_stop(entry.runtime_data)


async def async_remove_entry(hass: HomeAssistant, entry: Km200ConfigEntry) -> None:
    """Remove what belongs to a gateway, except its key."""
    async_delete_issue(hass, entry)


async def _async_stop(coordinator: Km200Coordinator) -> None:
    """Withdraw a release; if that fails the heat pump drops it after 4 minutes."""
    try:
        await coordinator.async_stop()
    except (Km200Error, TimeoutError) as err:
        coordinator.logger.debug("Release not withdrawn: %s", type(err).__name__)
