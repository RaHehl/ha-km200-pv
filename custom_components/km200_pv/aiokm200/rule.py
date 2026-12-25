"""Decide when solar surplus is released; no clock, network or Home Assistant."""

from collections import deque
from dataclasses import dataclass

SAMPLES = 6
START_RESERVE = 350
RELEASE_MARGIN = 250
DEMAND_JUMP = 500
MAX_DEMAND = 3750


@dataclass(frozen=True, slots=True)
class PowerSample:
    """Simultaneous power values in W."""

    surplus: float
    heat_pump: float

    @property
    def available(self) -> float:
        """Return what the heat pump could use, including its present consumption."""
        return self.surplus + self.heat_pump


class SurplusRule:
    """Release while the averaged surplus covers the demand of the heat pump."""

    def __init__(self) -> None:
        """Start locked and without samples."""
        self._samples: deque[PowerSample | None] = deque(maxlen=SAMPLES)
        self._granted_demand: int | None = None

    @property
    def available(self) -> float | None:
        """Return the averaged power the heat pump could use."""
        samples = self._valid_samples()
        return sum(s.available for s in samples) / SAMPLES if samples else None

    def add_sample(self, sample: PowerSample | None) -> None:
        """Add a measurement; None marks an invalid one."""
        self._samples.append(sample)

    def update(self, demand: int | None) -> int:
        """Return the power to release for the demand; None means unusable."""
        if not self._is_justified(demand):
            self._granted_demand = None
        if demand is None or self._granted_demand is None:
            return 0
        return demand + RELEASE_MARGIN

    def _is_justified(self, demand: int | None) -> bool:
        samples = self._valid_samples()
        if not samples or demand is None or not 0 < demand <= MAX_DEMAND:
            return False
        if (
            self._granted_demand is not None
            and demand - self._granted_demand <= DEMAND_JUMP
        ):
            return sum(s.surplus for s in samples) >= 0
        if sum(s.available for s in samples) / SAMPLES < demand + START_RESERVE:
            return False
        self._granted_demand = demand
        return True

    def _valid_samples(self) -> list[PowerSample]:
        samples = [sample for sample in self._samples if sample is not None]
        return samples if len(samples) == SAMPLES else []
