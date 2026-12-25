"""Tests for the surplus rule."""

import pytest

from custom_components.km200_pv.aiokm200.rule import PowerSample, SurplusRule


def fill(rule: SurplusRule, available: float, heat_pump: float = 0) -> None:
    for _ in range(6):
        rule.add_sample(PowerSample(available - heat_pump, heat_pump))


def test_no_release_before_six_samples() -> None:
    rule = SurplusRule()
    for _ in range(5):
        rule.add_sample(PowerSample(8500, 0))
    assert rule.available is None
    assert rule.update(1000) == 0
    rule.add_sample(PowerSample(8500, 0))
    assert rule.update(1000) == 1250


@pytest.mark.parametrize(
    ("available", "demand", "release"),
    [
        (2350, 2000, 2250),
        (2349, 2000, 0),
        (9000, 0, 0),
        (9000, None, 0),
        (9000, 3750, 4000),
        (9000, 3751, 0),
    ],
)
def test_start(available: float, demand: int | None, release: int) -> None:
    rule = SurplusRule()
    fill(rule, available)
    assert rule.update(demand) == release


def test_own_consumption_does_not_end_the_release() -> None:
    rule = SurplusRule()
    fill(rule, 2400)
    rule.update(2000)
    fill(rule, 2400, heat_pump=2100)
    assert rule.update(2000) == 2250


@pytest.mark.parametrize(("surplus", "release"), [(0, 2250), (-1, 0)])
def test_end(surplus: float, release: int) -> None:
    rule = SurplusRule()
    fill(rule, 2400)
    rule.update(2000)
    fill(rule, 2000 + surplus, heat_pump=2000)
    assert rule.update(2000) == release


def test_an_invalid_sample_ends_the_release() -> None:
    rule = SurplusRule()
    fill(rule, 9000)
    assert rule.update(2000)
    rule.add_sample(None)
    assert rule.update(2000) == 0
    for _ in range(5):
        rule.add_sample(PowerSample(9000, 0))
        assert rule.update(2000) == 0
    rule.add_sample(PowerSample(9000, 0))
    assert rule.update(2000) == 2250


def test_demand_jump_needs_enough_surplus() -> None:
    rule = SurplusRule()
    fill(rule, 1000)
    assert rule.update(500) == 750
    assert rule.update(1000) == 1250
    assert rule.update(1001) == 0


def test_a_justified_jump_becomes_the_new_reference() -> None:
    rule = SurplusRule()
    fill(rule, 2000)
    assert rule.update(500) == 750
    assert rule.update(1600) == 1850
    fill(rule, 1700, heat_pump=1600)
    assert rule.update(2100) == 2350


def test_demand_zero_ends_the_release() -> None:
    rule = SurplusRule()
    fill(rule, 2400)
    rule.update(2000)
    assert rule.update(0) == 0
