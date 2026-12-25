"""Test that the templates in the README do what it promises."""

from datetime import timedelta
from pathlib import Path
import re

from freezegun.api import FrozenDateTimeFactory
import pytest

from homeassistant.core import HomeAssistant
from homeassistant.helpers.template import Template

README = (Path(__file__).parent.parent / "README.md").read_text(encoding="utf-8")
STATES = [
    match.group(1) for match in re.finditer(r"State:\n(\{\{.*?\}\})", README, re.DOTALL)
]
AVAILABILITY = re.search(r"Availability:\n(\{\{.*?\}\})", README, re.DOTALL)


def report(hass: HomeAssistant, name: str, value: str) -> None:
    """Report a value, even if it is the same as before."""
    hass.states.async_set(name, value)


@pytest.fixture
def house(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    """Report all values."""
    report(hass, "sensor.solar_power", "6000")
    report(hass, "sensor.home_consumption", "5000")
    report(hass, "sensor.wallbox_power", "3500")
    report(hass, "select.wallbox_mode", "Eco")
    report(hass, "sensor.battery_level", "50")


@pytest.mark.usefixtures("house")
@pytest.mark.parametrize(
    ("template", "surplus"), zip(STATES, (1000, 4500, -2000), strict=True)
)
def test_surplus(hass: HomeAssistant, template: str, surplus: float) -> None:
    """Test the three examples."""
    assert Template(template, hass).async_render() == surplus


@pytest.mark.usefixtures("house")
def test_availability(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    """Test that a silent or missing sensor makes the surplus unavailable."""
    assert AVAILABILITY
    template = Template(AVAILABILITY.group(1), hass)
    assert template.async_render() is True
    freezer.tick(timedelta(seconds=121))
    report(hass, "sensor.home_consumption", "5000")
    assert template.async_render() is False
    report(hass, "sensor.solar_power", "6000")
    assert template.async_render() is True
    report(hass, "sensor.solar_power", "unavailable")
    assert template.async_render() is False
