"""Tests for PV Surplus for KM200."""

from homeassistant.const import ATTR_UNIT_OF_MEASUREMENT, UnitOfPower
from homeassistant.core import HomeAssistant

GATEWAY_ID = "123456789"
HOST = "192.0.2.10"
KEY = "ab" * 32
SURPLUS = "sensor.surplus"


def set_surplus(hass: HomeAssistant, value: str = "4.3") -> None:
    """Report the surplus in kW."""
    hass.states.async_set(
        SURPLUS, value, {ATTR_UNIT_OF_MEASUREMENT: UnitOfPower.KILO_WATT}
    )
