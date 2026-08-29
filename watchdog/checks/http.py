"""HTTP check: GET the URL, record status + latency, optional keyword match."""

from __future__ import annotations

import time
import urllib.error
import urllib.request

from . import CheckResult

USER_AGENT = "watchdog/0.1 (+https://github.com/; stdlib urllib)"


def check(target: str, timeout: float, keyword: str | None = None) -> CheckResult:
    """Fetch ``target`` and return up/down with latency in ms.

    Any 2xx/3xx counts as up (redirects are followed by urllib by default,
    so a 3xx that lands on a 500 correctly fails). If ``keyword`` is set the
    response body must contain it — a 200 page that says "Database error"
    is not up.
    """
    req = urllib.request.Request(target, headers={"User-Agent": USER_AGENT})
    start = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = getattr(resp, "status", resp.getcode())
            body = resp.read(2_000_000)  # cap at ~2MB; we only grep a keyword
        latency_ms = (time.perf_counter() - start) * 1000.0
    except urllib.error.HTTPError as exc:
        # 4xx/5xx: urllib raises, but the server did answer.
        latency_ms = (time.perf_counter() - start) * 1000.0
        return CheckResult("down", latency_ms, f"HTTP {exc.code}")
    except Exception as exc:  # timeout, DNS, connection refused, TLS...
        latency_ms = (time.perf_counter() - start) * 1000.0
        return CheckResult("down", latency_ms, f"{type(exc).__name__}: {exc}")

    if not (200 <= status < 400):
        return CheckResult("down", latency_ms, f"HTTP {status}")

    if keyword:
        if keyword.encode("utf-8", "replace") not in body:
            return CheckResult("down", latency_ms, f"HTTP {status}, keyword {keyword!r} missing")
        return CheckResult("up", latency_ms, f"HTTP {status}, keyword found")
    return CheckResult("up", latency_ms, f"HTTP {status}")
