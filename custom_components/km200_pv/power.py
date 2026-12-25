"""Read the surplus sensor the user selected."""

import math

from homeassistant.const import ATTR_UNIT_OF_MEASUREMENT, UnitOfPower
from homeassistant.core import HomeAssistant
from homeassistant.util.unit_conversion import PowerConverter


def read_power(hass: HomeAssistant, entity_id: str) -> float | None:
    """Return the power in W, None if the sensor has no value.

    The age of the state says nothing: a template sensor is silent while its value
    stays the same, and it hides that one of its sources is silent.
    """
    if (state := hass.states.get(entity_id)) is None:
        return None
    unit = state.attributes.get(ATTR_UNIT_OF_MEASUREMENT)
    if unit not in PowerConverter.VALID_UNITS:
        return None
    try:
        value = float(state.state)
    except ValueError:
        return None
    if not math.isfinite(value):
        return None
    return PowerConverter.convert(value, unit, UnitOfPower.WATT)
