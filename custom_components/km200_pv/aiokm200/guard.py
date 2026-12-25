"""Tell own writes from those of another controller."""

from collections import deque

from .models import EXPIRED_RELEASE

# A write can reach the heat pump late and after a newer one.
OWN_WRITE_WINDOW = 120


class WriteGuard:
    """Remember own writes and notice values that came from somewhere else."""

    def __init__(self) -> None:
        """Start without any own write."""
        self._sent: deque[tuple[float, int]] = deque()
        self._accepted: int | None = None
        self._was_foreign = False

    def record_sent(self, value: int, now: float) -> None:
        """Remember a value before it is sent, the answer may get lost."""
        self._sent.append((now, value))

    def record_accepted(self, value: int) -> None:
        """Remember the last value the gateway confirmed."""
        self._accepted = value

    def detects_other_controller(self, value: int, now: float) -> bool:
        """Return True when a foreign value shows up twice in a row."""
        is_repeated = self._was_foreign
        self._was_foreign = not self.is_own(value, now)
        return is_repeated and self._was_foreign

    def is_own(self, value: int, now: float) -> bool:
        """Return if the value may come from an own write."""
        while self._sent and now - self._sent[0][0] > OWN_WRITE_WINDOW:
            self._sent.popleft()
        return value in (EXPIRED_RELEASE, self._accepted) or any(
            value == sent for _, sent in self._sent
        )
