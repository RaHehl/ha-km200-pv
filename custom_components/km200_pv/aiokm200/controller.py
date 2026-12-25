"""Act as the energy manager of the heat pump."""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, replace
from enum import StrEnum
import math
import time

from .client import Km200Client
from .exceptions import (
    Km200ConnectionError,
    Km200ResponseError,
    UnsupportedHeatPumpError,
)
from .guard import WriteGuard
from .models import (
    ACTIVITY,
    CONTROLLER_STATE,
    DEMAND,
    EXPIRED_RELEASE,
    MAX_RELEASE,
    POWER,
    RELEASE,
    Activity,
    SystemInfo,
)
from .rule import PowerSample, SurplusRule

MAX_AGE = 120
# Without a controller the heat pump reports a demand of 0.
DEMAND_SETTLING_TIME = 300
PREPARATION_TIME = 300
CYCLE_TIME = 30
# Longer than the four minutes after which the heat pump drops a release.
MAX_WAITING_TIME = 360


class Phase(StrEnum):
    """Role of this library at the gateway.

    Displaced means that another controller is present: nothing is written until
    `start` is called again.
    """

    OBSERVING = "observing"
    WAITING = "waiting"
    PREPARING = "preparing"
    ACTIVE = "active"
    DISPLACED = "displaced"


WRITING_PHASES = (Phase.PREPARING, Phase.ACTIVE)


@dataclass(frozen=True, slots=True)
class HeatPumpState:
    """Values read in one cycle."""

    has_controller: bool
    activity: Activity
    power: int
    demand: int


@dataclass(frozen=True, slots=True)
class ControllerStatus:
    """Result of a cycle; while observing, the release is only calculated."""

    heat_pump: HeatPumpState
    phase: Phase
    demand: int | None
    available: float | None
    release: int


class SurplusController:
    """Read the heat pump and release solar surplus.

    Call `add_measurement` and `run_cycle` every 30 seconds, independently of
    each other, because the gateway can take a minute to answer.
    """

    def __init__(
        self,
        client: Km200Client,
        clock: Callable[[], float] | None = None,
    ) -> None:
        """Start observing."""
        self._client = client
        self._clock = clock or time.monotonic
        self._lock = asyncio.Lock()
        self._rule = SurplusRule()
        self._guard = WriteGuard()
        self._phase = Phase.OBSERVING
        self._phase_start = 0.0
        self._waiting_time = 0.0
        self._status: ControllerStatus | None = None
        self._status_time = 0.0
        self._heat_pump: HeatPumpState | None = None
        self._heat_pump_time = 0.0
        self._controller_since: float | None = None

    def add_measurement(self, surplus: float | None) -> None:
        """Add the current surplus in W; None marks a value that is not available.

        The surplus is what is left of the solar power after all consumers,
        including the heat pump. It is negative when the consumption is higher.
        """
        heat_pump = self._recent_heat_pump()
        if (
            surplus is None
            or not math.isfinite(surplus)
            or heat_pump is None
            or heat_pump.power > MAX_RELEASE
        ):
            self._rule.add_sample(None)
        else:
            self._rule.add_sample(PowerSample(surplus, heat_pump.power))

    def start(self, info: SystemInfo) -> None:
        """Take the controller role once no other controller is present."""
        if not info.is_supported:
            raise UnsupportedHeatPumpError(f"Heat pump {info.heat_pump_id}")
        if self._phase not in (Phase.OBSERVING, Phase.DISPLACED):
            return
        self._guard = WriteGuard()
        self._waiting_time = 0.0
        self._phase = Phase.WAITING

    async def stop(self) -> None:
        """Give up the controller role and withdraw an own release."""
        was_writing = self._phase in WRITING_PHASES
        self._phase = Phase.OBSERVING
        if not was_writing:
            return
        async with self._lock:
            value = await self._client.read(RELEASE)
            if self._guard.is_own(value, self._clock()):
                await self._client.write_release(0)

    async def run_cycle(self) -> ControllerStatus:
        """Read all values and write the release if this is the controller.

        The gateway often misses a request, so an error is only raised when there
        was no complete cycle for two minutes.
        """
        async with self._lock:
            try:
                self._status = await self._run_cycle()
            except Km200ConnectionError, Km200ResponseError:
                if self._status is None or self._is_old(self._status_time):
                    raise
                return replace(self._status, phase=self._phase)
            self._status_time = self._clock()
            return self._status

    async def _run_cycle(self) -> ControllerStatus:
        last_time = self._heat_pump_time
        try:
            heat_pump = await self._read_heat_pump()
        except Km200ConnectionError, Km200ResponseError:
            # An own release must not outlive the values it is based on.
            if self._recent_heat_pump() is None and self._phase in WRITING_PHASES:
                self._rule.update(None)
                await self._write(0)
            raise
        demand = self._usable_demand(heat_pump)
        release = self._rule.update(demand)
        if self._phase is Phase.WAITING:
            await self._wait_for_free_role(heat_pump, self._heat_pump_time - last_time)
        if (
            self._phase is Phase.PREPARING
            and self._clock() - self._phase_start >= PREPARATION_TIME
        ):
            self._phase = Phase.ACTIVE
        if self._phase not in (Phase.OBSERVING, Phase.ACTIVE):
            release = 0
        if self._phase in WRITING_PHASES:
            await self._write(release)
        return ControllerStatus(
            heat_pump, self._phase, demand, self._rule.available, release
        )

    async def _read_heat_pump(self) -> HeatPumpState:
        controller_state = await self._client.read(CONTROLLER_STATE)
        heat_pump = HeatPumpState(
            has_controller=controller_state != 0,
            activity=Activity(await self._client.read(ACTIVITY)),
            power=await self._client.read(POWER),
            demand=await self._client.read(DEMAND),
        )
        if not heat_pump.has_controller:
            self._controller_since = None
        elif self._controller_since is None or not self._recent_heat_pump():
            self._controller_since = self._clock()
        self._heat_pump = heat_pump
        self._heat_pump_time = self._clock()
        return heat_pump

    def _recent_heat_pump(self) -> HeatPumpState | None:
        return None if self._is_old(self._heat_pump_time) else self._heat_pump

    def _is_old(self, timestamp: float) -> bool:
        return self._clock() - timestamp > MAX_AGE

    def _usable_demand(self, heat_pump: HeatPumpState) -> int | None:
        if (
            heat_pump.activity in (Activity.FAULT, Activity.UNKNOWN)
            or self._controller_since is None
            or self._clock() - self._controller_since < DEMAND_SETTLING_TIME
        ):
            return None
        return heat_pump.demand

    async def _wait_for_free_role(
        self, heat_pump: HeatPumpState, elapsed: float
    ) -> None:
        release = await self._client.read(RELEASE)
        if self._phase is not Phase.WAITING:
            return
        if release == EXPIRED_RELEASE and not heat_pump.has_controller:
            self._phase = Phase.PREPARING
            self._phase_start = self._clock()
            return
        # Time without an answer does not count, the controller may have left.
        self._waiting_time += min(elapsed, CYCLE_TIME)
        if self._waiting_time >= MAX_WAITING_TIME:
            self._phase = Phase.DISPLACED

    async def _write(self, release: int) -> None:
        value = await self._client.read(RELEASE)
        now = self._clock()
        if self._guard.detects_other_controller(value, now):
            self._phase = Phase.DISPLACED
        # `stop` may have been called while waiting for the answer.
        if self._phase not in WRITING_PHASES:
            return
        self._guard.record_sent(release, now)
        await self._client.write_release(release)
        self._guard.record_accepted(release)
