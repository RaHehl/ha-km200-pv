"""Data exchanged with the gateway."""

from dataclasses import dataclass
from enum import IntEnum
from typing import override

EXPIRED_RELEASE = 0xFFFF
MAX_RELEASE = 4000


@dataclass(frozen=True, slots=True)
class Register:
    """A value of the heat pump, addressed through the gateway."""

    type_id: int
    offset: int
    size: int

    @property
    def address(self) -> str:
        """Return the address in the gateway's notation, 08 is the heat pump."""
        return f"08{self.type_id:04x}{self.offset:02x}"


class Activity(IntEnum):
    """What the heat pump is doing."""

    UNKNOWN = -1
    OFF = 0
    HEATING = 1
    COOLING = 2
    HOT_WATER = 3
    POOL = 4
    POOL_HEATING = 5
    DEFROST = 6
    FAULT = 7

    @classmethod
    @override
    def _missing_(cls, value: object) -> Activity:
        return cls.UNKNOWN


CONTROLLER_STATE = Register(0x04AC, 0, 1)
ACTIVITY = Register(0x048D, 7, 1)
POWER = Register(0x04AA, 0, 2)
DEMAND = Register(0x04AA, 10, 2)
RELEASE = Register(0x04A7, 0, 2)


@dataclass(frozen=True, slots=True)
class SystemInfo:
    """Identity of the gateway and the heat pump behind it."""

    gateway_id: str
    gateway_model: str
    gateway_firmware: str
    heat_pump_id: str
    heat_pump_firmware: str

    @property
    def is_supported(self) -> bool:
        """Return if the heat pump is known to use the registers above.

        The versions do not matter: every answer is checked, and nothing is written
        when a register is missing.
        """
        return self.heat_pump_id in SUPPORTED_HEAT_PUMPS


# Newer models, for example ID 8, keep the release at another offset.
SUPPORTED_HEAT_PUMPS = frozenset({"172"})
