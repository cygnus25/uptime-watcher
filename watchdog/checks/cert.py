"""Certificate expiry check — stdlib ssl only, no cryptography.

We do a real TLS handshake with the default trust store and read the parsed
peer certificate via ``SSLSocket.getpeercert()``. The ``notAfter`` field is
an RFC 2822-ish UTC string ("Aug 12 23:59:59 2026 GMT") which we parse with
``email.utils.parsedate_to_datetime`` (stdlib, and it handles that format
exactly).

States:
  up   — more than warn_days remaining
  warn — valid but expiring within warn_days (scheduler alerts once/day)
  down — expired, or handshake failed
"""

from __future__ import annotations

import socket
import ssl
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

from . import CheckResult


def days_remaining(not_after: str, now: datetime | None = None) -> float:
    """Whole+fractional days between ``now`` and an X.509 notAfter string."""
    expiry = parsedate_to_datetime(not_after)
    if expiry.tzinfo is None:
        expiry = expiry.replace(tzinfo=timezone.utc)
    now = now or datetime.now(timezone.utc)
    return (expiry - now).total_seconds() / 86400.0


def evaluate(days: float, warn_days: int) -> CheckResult:
    """Pure state math, split out so it can be unit-tested without TLS."""
    label = f"{days:.1f} days remaining"
    if days < 0:
        return CheckResult("down", None, f"certificate EXPIRED ({label})")
    if days < warn_days:
        return CheckResult("warn", None, f"expiring soon ({label}, warn at {warn_days}d)")
    return CheckResult("up", None, label)


def check(target: str, timeout: float, warn_days: int = 14) -> CheckResult:
    """``target`` is "host:port". Handshake, read notAfter, classify."""
    host, _, port_s = target.rpartition(":")
    port = int(port_s) if port_s.isdigit() else 443
    if not host:
        return CheckResult("down", None, f"bad target {target!r}, expected host:port")

    ctx = ssl.create_default_context()  # verifies against the system CA store
    start = time.perf_counter()
    try:
        with socket.create_connection((host, port), timeout=timeout) as raw:
            with ctx.wrap_socket(raw, server_hostname=host) as tls:
                latency_ms = (time.perf_counter() - start) * 1000.0
                cert = tls.getpeercert()  # parsed=True by default
    except Exception as exc:
        latency_ms = (time.perf_counter() - start) * 1000.0
        return CheckResult("down", latency_ms, f"TLS handshake failed: {type(exc).__name__}: {exc}")

    not_after = (cert or {}).get("notAfter")
    if not not_after:
        return CheckResult("down", latency_ms, "no notAfter in peer certificate")
    result = evaluate(days_remaining(not_after), warn_days)
    result.latency_ms = latency_ms
    return result
