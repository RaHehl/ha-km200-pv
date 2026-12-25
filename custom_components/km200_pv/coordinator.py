"""Coordinator for the PV Surplus for KM200 integration."""

import asyncio
from datetime import datetime, timedelta
import logging
from typing import override

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.update_coordinator import (
    DataUpdateCoordinator,
    UpdateFailed,
    UpdateFailedUnreachable,
)

from .aiokm200 import (
    ControllerStatus,
    Km200AuthenticationError,
    Km200Client,
    Km200ConnectionError,
    Km200Error,
    Phase,
    SurplusController,
    SystemInfo,
    UnsupportedHeatPumpError,
)
from .const import (
    CONF_CONTROL,
    CONF_KEY,
    CONF_SURPLUS_SENSOR,
    DOMAIN,
    ISSUE_OTHER_CONTROLLER,
)
from .power import read_power

_LOGGER = logging.getLogger(__name__)

INTERVAL = timedelta(seconds=30)
STOP_TIMEOUT = 20

type Km200ConfigEntry = ConfigEntry[Km200Coordinator]


class Km200Coordinator(DataUpdateCoordinator[ControllerStatus]):
    """Measure the surplus and run the controller.

    It uses its own timer instead of an update interval: the controller has to go on
    when all entities are disabled, and the measurements when the gateway is slow.
    """

    config_entry: Km200ConfigEntry
    info: SystemInfo

    def __init__(self, hass: HomeAssistant, entry: Km200ConfigEntry) -> None:
        """Initialize the coordinator."""
        super().__init__(hass, _LOGGER, name=DOMAIN, config_entry=entry)
        self._client = Km200Client(
            async_get_clientsession(hass),
            entry.data[CONF_HOST],
            bytes.fromhex(entry.data[CONF_KEY]),
        )
        self._controller = SurplusController(self._client)
        self._cycle: asyncio.Task[None] | None = None

    @property
    def is_controlling(self) -> bool:
        """Return if the user handed over the controller role."""
        return bool(self.config_entry.options.get(CONF_CONTROL))

    @override
    async def _async_setup(self) -> None:
        """Identify the system and take the controller role again."""
        try:
            self.info = await self._client.get_system_info()
            if self.is_controlling:
                self._controller.start(self.info)
        except UnsupportedHeatPumpError:
            self._store_control(is_controlling=False)
        except Km200Error as err:
            raise _translate(err) from err

    @override
    async def _async_update_data(self) -> ControllerStatus:
        """Run one cycle of the controller."""
        try:
            status = await self._controller.run_cycle()
        except Km200Error as err:
            raise _translate(err) from err
        if status.phase is Phase.DISPLACED and self.is_controlling:
            self._store_control(is_controlling=False)
            self._create_issue()
        return status

    @callback
    def async_start(self) -> None:
        """Start the timer; it ends with the config entry."""
        self.config_entry.async_on_unload(
            async_track_time_interval(
                self.hass, self._async_tick, INTERVAL, cancel_on_shutdown=True
            )
        )

    @callback
    def _async_tick(self, _now: datetime) -> None:
        self._controller.add_measurement(
            read_power(self.hass, self.config_entry.options[CONF_SURPLUS_SENSOR])
        )
        if self._cycle is None or self._cycle.done():
            self._cycle = self.config_entry.async_create_background_task(
                self.hass, self.async_refresh(), f"{DOMAIN} cycle"
            )

    @callback
    def async_start_control(self) -> None:
        """Take the controller role."""
        self._controller.start(self.info)
        self._store_control(is_controlling=True)
        async_delete_issue(self.hass, self.config_entry)

    async def async_stop_control(self) -> None:
        """Give up the controller role for good."""
        self._store_control(is_controlling=False)
        await self.async_stop()

    async def async_stop(self) -> None:
        """Withdraw an own release, without waiting for a slow gateway."""
        if self._cycle:
            self._cycle.cancel()
        async with asyncio.timeout(STOP_TIMEOUT):
            await self._controller.stop()

    @callback
    def _store_control(self, *, is_controlling: bool) -> None:
        self.hass.config_entries.async_update_entry(
            self.config_entry,
            options={**self.config_entry.options, CONF_CONTROL: is_controlling},
        )

    @callback
    def _create_issue(self) -> None:
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            _issue_id(self.config_entry),
            config_entry_id=self.config_entry.entry_id,
            is_fixable=False,
            is_persistent=True,
            severity=ir.IssueSeverity.WARNING,
            translation_key=ISSUE_OTHER_CONTROLLER,
        )


@callback
def async_delete_issue(hass: HomeAssistant, entry: Km200ConfigEntry) -> None:
    """Delete the repair issue of a config entry."""
    ir.async_delete_issue(hass, DOMAIN, _issue_id(entry))


def _issue_id(entry: Km200ConfigEntry) -> str:
    return f"{ISSUE_OTHER_CONTROLLER}_{entry.entry_id}"


def _translate(err: Km200Error) -> Exception:
    if isinstance(err, Km200AuthenticationError):
        return ConfigEntryAuthFailed(
            translation_domain=DOMAIN, translation_key="invalid_key"
        )
    if isinstance(err, Km200ConnectionError):
        return UpdateFailedUnreachable(
            translation_domain=DOMAIN, translation_key="cannot_connect"
        )
    return UpdateFailed(translation_domain=DOMAIN, translation_key="invalid_answer")
