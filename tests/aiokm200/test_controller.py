"""Tests for the controller role, next to a heat pump that behaves like the real one."""

import asyncio
from dataclasses import dataclass
import math

from aiohttp import web
import pytest

from custom_components.km200_pv.aiokm200 import (
    Activity,
    ControllerStatus,
    Km200Client,
    Km200ConnectionError,
    Km200ResponseError,
    Phase,
    SurplusController,
    SystemInfo,
    UnsupportedHeatPumpError,
)

from .fake_gateway import NO_RELEASE, Clock, FakeGateway

SUNNY = 5500
CLOUDY = -200


@dataclass
class House:
    """Move time, sun and heat pump forward together."""

    controller: SurplusController
    gateway: FakeGateway
    clock: Clock
    info: SystemInfo
    other_controller: int | None = None

    def start(self) -> None:
        self.controller.start(self.info)

    async def run(
        self, minutes: float, surplus: float | None = SUNNY
    ) -> ControllerStatus:
        for _ in range(int(minutes * 2)):
            self.clock.now += 30
            if self.other_controller is not None:
                self.gateway.write_as_other(self.other_controller)
            self.controller.add_measurement(surplus)
            status = await self.controller.run_cycle()
        return status


@pytest.fixture
def house(
    controller: SurplusController, gateway: FakeGateway, clock: Clock, info: SystemInfo
) -> House:
    gateway.demand = 2000
    return House(controller, gateway, clock, info)


@pytest.fixture
async def active_house(house: House) -> House:
    house.start()
    status = await house.run(9)
    assert status.phase is Phase.ACTIVE
    assert status.release == 2250
    return house


async def test_observing_never_writes(house: House) -> None:
    status = await house.run(20)
    assert status.phase is Phase.OBSERVING
    assert not status.heat_pump.has_controller
    assert status.demand is None
    assert house.gateway.writes == []


async def test_observing_next_to_another_controller(house: House) -> None:
    house.other_controller = 0
    status = await house.run(4)
    assert status.heat_pump.has_controller
    assert status.demand is None
    status = await house.run(4)
    assert status.demand == 2000
    assert status.release == 2250
    assert house.gateway.writes == []


async def test_start_writes_zero_for_five_minutes(house: House) -> None:
    house.start()
    status = await house.run(5)
    assert status.phase is Phase.PREPARING
    assert set(house.gateway.writes) == {0}
    status = await house.run(4)
    assert status.phase is Phase.ACTIVE
    assert house.gateway.writes[-1] == 2250


async def test_starting_twice_changes_nothing(active_house: House) -> None:
    active_house.start()
    assert (await active_house.run(0.5)).phase is Phase.ACTIVE


async def test_no_start_with_an_unsupported_heat_pump(client: Km200Client) -> None:
    info = SystemInfo("1", "iCom_Low_NSC_v1", "04.08.03", "8", "01.20")
    with pytest.raises(UnsupportedHeatPumpError):
        SurplusController(client).start(info)


async def test_no_takeover_while_another_controller_is_active(house: House) -> None:
    house.other_controller = 0
    house.start()
    status = await house.run(6)
    assert status.phase is Phase.DISPLACED
    # The other controller fails later on: the role is still not taken over.
    house.other_controller = None
    status = await house.run(20)
    assert status.phase is Phase.DISPLACED
    assert house.gateway.writes == []


async def test_restart_waits_until_the_own_release_has_expired(
    active_house: House, client: Km200Client
) -> None:
    house = active_house
    house.controller = SurplusController(client, house.clock)
    house.start()
    writes = len(house.gateway.writes)
    status = await house.run(4)
    assert status.phase is Phase.WAITING
    assert len(house.gateway.writes) == writes
    status = await house.run(1)
    assert status.phase is Phase.PREPARING
    assert set(house.gateway.writes[writes:]) == {0}


async def test_release_ends_without_sun(active_house: House) -> None:
    status = await active_house.run(3, CLOUDY)
    assert status.release == 0
    assert active_house.gateway.writes[-1] == 0


async def test_release_ends_when_a_sensor_fails(active_house: House) -> None:
    status = await active_house.run(0.5, None)
    assert status.release == 0
    assert status.available is None


async def test_release_ends_with_a_fault(active_house: House) -> None:
    active_house.gateway.activity = Activity.FAULT
    status = await active_house.run(0.5)
    assert status.heat_pump.activity is Activity.FAULT
    assert status.demand is None
    assert active_house.gateway.writes[-1] == 0


async def test_another_controller_is_noticed(active_house: House) -> None:
    house = active_house
    writes = len(house.gateway.writes)
    house.other_controller = 800
    status = await house.run(0.5)
    assert status.phase is Phase.ACTIVE
    status = await house.run(0.5)
    assert status.phase is Phase.DISPLACED
    await house.run(5)
    # One write after the first foreign value, then never again, not even a zero.
    assert len(house.gateway.writes) == writes + 1
    await house.controller.stop()
    assert len(house.gateway.writes) == writes + 1


async def test_a_single_late_own_write_is_no_other_controller(
    active_house: House,
) -> None:
    house = active_house
    house.gateway.demand = 1500
    await house.run(0.5)
    assert house.gateway.writes[-1] == 1750
    for _ in range(3):
        house.other_controller = 2250  # the previous own value arrives again
        status = await house.run(0.5)
        assert status.phase is Phase.ACTIVE


async def test_no_write_when_the_release_cannot_be_read(active_house: House) -> None:
    house = active_house
    writes = len(house.gateway.writes)

    async def fail_release_read(request: web.Request) -> None:
        if request.query.get("emsData") == "0804a70002":
            raise web.HTTPInternalServerError

    house.gateway.on_request = fail_release_read
    await house.run(2)
    with pytest.raises(Km200ConnectionError):
        await house.run(0.5)
    assert len(house.gateway.writes) == writes


async def test_an_unanswered_write_counts_as_own(active_house: House) -> None:
    house = active_house
    house.gateway.demand = 1700

    async def fail_write(request: web.Request) -> None:
        if request.method == "PUT":
            house.gateway.write_as_other(1950)  # arrived, but reported as failed
            raise web.HTTPInternalServerError

    house.gateway.on_request = fail_write
    await house.run(1.5)
    house.gateway.on_request = None
    assert (await house.run(0.5)).phase is Phase.ACTIVE


@pytest.mark.parametrize("error", [500, "040804AA0A020xF1"])
async def test_release_ends_when_a_value_is_missing(
    active_house: House, error: int | str
) -> None:
    house = active_house

    async def fail_demand_read(request: web.Request) -> None:
        if request.query.get("emsData") == "0804aa0a02":
            house.gateway.failures = [error]

    house.gateway.on_request = fail_demand_read
    status = await house.run(2)
    assert status.release == 2250
    assert house.gateway.release == 2250
    with pytest.raises((Km200ConnectionError, Km200ResponseError)):
        await house.run(0.5)
    assert house.gateway.release == 0
    house.gateway.on_request = None
    assert (await house.run(0.5)).phase is Phase.ACTIVE


async def test_first_cycle_without_an_answer(house: House) -> None:
    house.gateway.failures = [500, 500]
    with pytest.raises(Km200ConnectionError):
        await house.run(0.5)


@pytest.mark.parametrize("surplus", [math.nan, math.inf, -math.inf])
async def test_a_surplus_without_a_number(active_house: House, surplus: float) -> None:
    status = await active_house.run(0.5, surplus)
    assert status.available is None
    assert active_house.gateway.writes[-1] == 0


@pytest.mark.parametrize(
    ("attribute", "value"), [("power", 4001), ("demand", 4001), ("activity", 8)]
)
async def test_values_out_of_range_end_the_release(
    active_house: House, attribute: str, value: int
) -> None:
    setattr(active_house.gateway, attribute, value)
    # A measurement uses the power of the cycle before.
    await active_house.run(1)
    assert active_house.gateway.writes[-1] == 0


async def test_waiting_is_measured_in_time(house: House) -> None:
    house.other_controller = 0
    house.start()
    await house.run(0.5)
    for _ in range(20):
        house.clock.now += 5
        status = await house.controller.run_cycle()
    assert status.phase is Phase.WAITING


async def test_expired_release_starts_with_zero_again(active_house: House) -> None:
    house = active_house
    house.gateway.release = NO_RELEASE
    house.clock.now += 300
    status = await house.run(4)
    assert status.phase is Phase.ACTIVE
    assert status.release == 0
    status = await house.run(4)
    assert status.release == 2250


async def test_old_values_are_not_used(active_house: House) -> None:
    house = active_house
    house.clock.now += 121
    house.controller.add_measurement(SUNNY)
    status = await house.controller.run_cycle()
    assert status.available is None
    assert status.release == 0


async def test_stop_withdraws_the_release(active_house: House) -> None:
    await active_house.controller.stop()
    assert active_house.gateway.writes[-1] == 0
    writes = len(active_house.gateway.writes)
    status = await active_house.run(5)
    assert status.phase is Phase.OBSERVING
    assert len(active_house.gateway.writes) == writes


async def test_stop_without_writing_before(house: House) -> None:
    await house.controller.stop()
    house.start()
    await house.controller.stop()
    assert house.gateway.requests == []


async def test_stop_leaves_a_foreign_release_alone(active_house: House) -> None:
    writes = len(active_house.gateway.writes)
    active_house.gateway.write_as_other(800)
    await active_house.controller.stop()
    assert len(active_house.gateway.writes) == writes


@pytest.mark.parametrize("register", ["0804ac0001", "0804a70002"])
async def test_stop_during_a_cycle(active_house: House, register: str) -> None:
    house = active_house
    writes = len(house.gateway.writes)
    tasks: list[asyncio.Task[None]] = []

    async def stop(request: web.Request) -> None:
        if request.query.get("emsData") == register and not tasks:
            tasks.append(asyncio.create_task(house.controller.stop()))
            await asyncio.sleep(0)

    house.gateway.on_request = stop
    await house.run(0.5)
    await tasks[0]
    assert house.gateway.writes[writes:] == [0]


async def test_stop_while_waiting(house: House) -> None:
    house.start()

    async def stop(request: web.Request) -> None:
        if request.query.get("emsData") == "0804a70002":
            await house.controller.stop()

    house.gateway.on_request = stop
    status = await house.run(0.5)
    assert status.phase is Phase.OBSERVING
    assert house.gateway.writes == []
