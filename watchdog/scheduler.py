"""Scheduler: the poll loop and the alert state machine.

The state machine is a pure function (``decide``) separated from the I/O so
the tests can drive every transition without sockets, SQLite or Discord:

    up    -> down   : increment fails_in_a_row; alert once it reaches
                      fail_threshold (anti-flapping: a service that blips
                      once every hour shouldn't ping your phone hourly)
    down  -> down   : keep counting, no repeat alert
    down  -> up     : recovery alert (if alert_on_recovery)
    up    -> warn   : cert expiring — one alert per UTC day, deduped in DB
    warn  -> warn   : same day: silent; new day: alert again
    unknown -> *    : first check ever; record state, no alert (a restart
                      of the daemon must not spam "down" for things that
                      were already known-down before it died)
"""

from __future__ import annotations

import logging
import signal
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Optional

from . import alerting
from .checks import CheckResult, cert, dns, http, tcp
from .config import Config, ServiceConfig
from .store import Store, day_key, utc_now

log = logging.getLogger("watchdog")


# -- state machine -------------------------------------------------------------

@dataclass
class ServiceState:
    last_state: str = "unknown"
    fails_in_a_row: int = 0
    last_change_ts: Optional[float] = None


@dataclass
class Decision:
    new_state: ServiceState
    alert: Optional[str] = None  # "down" | "recovery" | "cert_warn" | None


def decide(
    prev: ServiceState,
    result: CheckResult,
    fail_threshold: int,
    alert_on_recovery: bool,
    cert_warn_already_today: bool,
    ts: float,
) -> Decision:
    """Pure transition logic. ``result.state`` is up/down/warn."""
    new = ServiceState(prev.last_state, prev.fails_in_a_row, prev.last_change_ts)
    observed = result.state

    if prev.last_state == "unknown":
        # First ever observation. up/warn are adopted silently; down only
        # flips the book of record (and alerts) once fail_threshold is
        # crossed — restart-silence for known-down services comes from the
        # persisted state, not from suppressing this.
        if observed == "down":
            new.fails_in_a_row = prev.fails_in_a_row + 1
            if new.fails_in_a_row >= fail_threshold:
                new.last_state = "down"
                new.last_change_ts = ts
                return Decision(new, "down")
            return Decision(new)  # stay unknown until threshold crossed
        new.last_state = observed
        new.fails_in_a_row = 0
        new.last_change_ts = ts
        return Decision(new)

    if observed == "down":
        new.fails_in_a_row += 1
        if prev.last_state != "down" and new.fails_in_a_row >= fail_threshold:
            new.last_state = "down"
            new.last_change_ts = ts
            return Decision(new, "down")
        # Below threshold: stay in the previous state so a single blip
        # never flips the book of record.
        return Decision(new)

    # observed is up or warn
    if prev.last_state == "down":
        new.last_state = observed
        new.fails_in_a_row = 0
        new.last_change_ts = ts
        return Decision(new, "recovery" if alert_on_recovery else None)

    if observed == "warn":
        new.last_state = "warn"
        new.fails_in_a_row = 0
        if not cert_warn_already_today:
            return Decision(new, "cert_warn")
        return Decision(new)

    # up (from up or warn): clear any warn state, reset counters
    new.last_state = "up"
    new.fails_in_a_row = 0
    return Decision(new)


# -- check dispatch -------------------------------------------------------------

def run_check(svc: ServiceConfig) -> CheckResult:
    if svc.kind == "http":
        return http.check(svc.url, svc.timeout_seconds, keyword=svc.keyword)
    if svc.kind == "dns":
        return dns.check(svc.domain, svc.timeout_seconds, resolver=svc.resolver)
    if svc.kind == "tcp":
        return tcp.check(f"{svc.host}:{svc.port}", svc.timeout_seconds)
    if svc.kind == "cert":
        return cert.check(f"{svc.cert_host}:{svc.cert_port}", svc.timeout_seconds, svc.warn_days)
    raise ValueError(f"unknown check kind {svc.kind!r} for service {svc.name!r}")


# -- orchestrator ---------------------------------------------------------------

class Orchestrator:
    """Ties config + store + checks + alerting together for one poll."""

    def __init__(self, cfg: Config, store: Store, poster: Callable[[str, str], bool] | None = None):
        self.cfg = cfg
        self.store = store
        # poster(url, text) -> bool; injectable so tests never hit Discord.
        self._poster = poster or alerting.post_webhook
        self._states: dict[str, ServiceState] = {}

    def _load_state(self, svc: ServiceConfig) -> ServiceState:
        if svc.name in self._states:
            return self._states[svc.name]
        row = self.store.get_service(svc.name)
        st = ServiceState(
            last_state=row["last_state"] if row else "unknown",
            fails_in_a_row=row["fails_in_a_row"] if row else 0,
            last_change_ts=row["last_check_ts"] if row else None,
        )
        self._states[svc.name] = st
        return st

    def poll_once(self, svc: ServiceConfig) -> CheckResult:
        self.store.ensure_service(svc.name, svc.kind, svc.target)
        result = run_check(svc)
        prev = self._load_state(svc)
        day = day_key()
        already = self.store.alert_already_sent_today(svc.name, "cert_warn", day)
        decision = decide(prev, result, svc.fail_threshold, self.cfg.alert_on_recovery, already, utc_now())

        self.store.record_check(svc.name, decision.new_state.last_state, result.latency_ms,
                                result.detail, decision.new_state.fails_in_a_row)
        self._states[svc.name] = decision.new_state

        if decision.alert:
            self._send_alert(svc, decision.alert, result, decision.new_state)
        return result

    def _send_alert(self, svc: ServiceConfig, kind: str, result: CheckResult, state: ServiceState) -> None:
        if kind == "down":
            text = alerting.down_message(svc.name, svc.target, result.detail, state.fails_in_a_row)
        elif kind == "recovery":
            downtime = None
            if state.last_change_ts:
                downtime = max(0.0, utc_now() - state.last_change_ts)
            text = alerting.recovery_message(svc.name, svc.target, result.detail, downtime)
        else:  # cert_warn
            text = alerting.cert_warning_message(svc.name, svc.target, result.detail)

        sent = self._poster(self.cfg.discord_webhook_url, text) if self.cfg.discord_webhook_url else False
        dedupe = day_key() if kind == "cert_warn" else None
        self.store.log_alert(svc.name, kind, result.detail, sent, dedupe_key=dedupe)
        log.info("alert %s for %s (webhook sent=%s)", kind, svc.name, sent)


# -- entry points ---------------------------------------------------------------

def check_once(cfg: Config) -> dict[str, CheckResult]:
    """Poll every service once. Returns name -> result. Exit code: 0 all up."""
    store = Store(cfg.db_path)
    try:
        store.prune()
        orch = Orchestrator(cfg, store)
        results = {}
        for svc in cfg.services:
            results[svc.name] = orch.poll_once(svc)
        return results
    finally:
        store.close()


def run_daemon(cfg: Config, stop_event: threading.Event | None = None) -> None:
    """Long-lived loop. Each tick, poll any service whose interval elapsed."""
    store = Store(cfg.db_path)
    orch = Orchestrator(cfg, store)
    pruned = store.prune()
    log.info("watchdog started: %d services, poll tick %ss, pruned %d old rows",
             len(cfg.services), cfg.poll_interval, pruned)

    stopping = stop_event or threading.Event()

    def _stop(signum, frame):
        log.info("signal %s, shutting down", signum)
        stopping.set()

    for sig in (signal.SIGINT, getattr(signal, "SIGTERM", None)):
        if sig is not None:
            try:
                signal.signal(sig, _stop)
            except (ValueError, OSError):
                pass  # not main thread / unsupported on this platform

    next_due: dict[str, float] = {s.name: 0.0 for s in cfg.services}
    try:
        while not stopping.is_set():
            now = time.monotonic()
            for svc in cfg.services:
                if stopping.is_set():
                    break
                if now >= next_due[svc.name]:
                    next_due[svc.name] = time.monotonic() + svc.interval_seconds
                    try:
                        orch.poll_once(svc)
                    except Exception:
                        log.exception("poll of %s raised; continuing", svc.name)
            stopping.wait(min(cfg.poll_interval, 5.0))
    finally:
        store.close()
        log.info("watchdog stopped")
