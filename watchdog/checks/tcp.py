"""TCP check: plain socket connect with a timeout, latency measured."""

from __future__ import annotations

import socket
import time

from . import CheckResult


def check(target: str, timeout: float) -> CheckResult:
    """``target`` is "host:port". Up if the TCP handshake completes."""
    host, _, port_s = target.rpartition(":")
    if not host or not port_s.isdigit():
        return CheckResult("down", None, f"bad target {target!r}, expected host:port")
    port = int(port_s)

    start = time.perf_counter()
    try:
        with socket.create_connection((host, port), timeout=timeout):
            latency_ms = (time.perf_counter() - start) * 1000.0
            return CheckResult("up", latency_ms, f"connected to {host}:{port}")
    except Exception as exc:
        latency_ms = (time.perf_counter() - start) * 1000.0
        return CheckResult("down", latency_ms, f"{type(exc).__name__}: {exc}")
