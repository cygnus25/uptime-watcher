"""Check plugins.

Every check module exposes the same signature:

    check(target, timeout) -> CheckResult

so the scheduler can treat HTTP, DNS, TCP and certificate checks uniformly.
"""

from dataclasses import dataclass
from typing import Optional


@dataclass
class CheckResult:
    """Outcome of a single probe.

    state is one of: "up", "down", "warn".
    "warn" is only produced by the cert check (expiring soon but still valid);
    the scheduler treats it as up-for-availability but alert-worthy once a day.
    """

    state: str
    latency_ms: Optional[float] = None
    detail: str = ""

    @property
    def ok(self) -> bool:
        return self.state in ("up", "warn")


def now_ms() -> float:
    import time

    return time.perf_counter() * 1000.0
