"""Circuit breaker for provider attempts.

5 failures inside 60 s opens the circuit for 120 s; after that a single probe
is allowed (half-open), and one success closes it again. Time is injected so
the behaviour is tested without sleeping.
"""

from __future__ import annotations

import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field


@dataclass
class CircuitBreaker:
    failure_threshold: int = 5
    window_s: float = 60.0
    open_s: float = 120.0
    clock: Callable[[], float] = time.monotonic
    name: str = ""
    _failures: deque[float] = field(default_factory=deque, repr=False)
    _open_until: float = 0.0
    _probe_in_flight: bool = False

    def _prune(self, now: float) -> None:
        horizon = now - self.window_s
        while self._failures and self._failures[0] < horizon:
            self._failures.popleft()

    @property
    def state(self) -> str:
        now = self.clock()
        if now < self._open_until:
            return "open"
        if self._open_until and now >= self._open_until:
            return "half_open"
        return "closed"

    def allow(self, now: float | None = None) -> bool:
        """May this provider be attempted right now?"""
        now = self.clock() if now is None else now
        if now < self._open_until:
            return False
        if self._open_until:
            # Half-open: exactly one probe at a time.
            if self._probe_in_flight:
                return False
            self._probe_in_flight = True
        return True

    def record_success(self) -> None:
        self._failures.clear()
        self._open_until = 0.0
        self._probe_in_flight = False

    def record_failure(self, now: float | None = None) -> None:
        now = self.clock() if now is None else now
        self._failures.append(now)
        self._prune(now)
        if len(self._failures) >= self.failure_threshold:
            self._open_until = now + self.open_s
            self._failures.clear()
        self._probe_in_flight = False

    def snapshot(self) -> dict[str, object]:
        now = self.clock()
        return {
            "name": self.name,
            "state": self.state,
            "failures": len(self._failures),
            "retry_in_s": max(0.0, round(self._open_until - now, 1)),
        }


class BreakerPool:
    """One breaker per provider id, created on first use."""

    def __init__(self, factory: Callable[[str], CircuitBreaker] | None = None) -> None:
        self._factory = factory or (lambda pid: CircuitBreaker(name=pid))
        self._breakers: dict[str, CircuitBreaker] = {}

    def get(self, provider_id: str) -> CircuitBreaker:
        breaker = self._breakers.get(provider_id)
        if breaker is None:
            breaker = self._factory(provider_id)
            self._breakers[provider_id] = breaker
        return breaker

    def reset(self) -> None:
        """Forget all circuit state after a route reload."""
        self._breakers.clear()

    def snapshot(self) -> list[dict[str, object]]:
        return [b.snapshot() for b in self._breakers.values()]
