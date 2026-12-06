"""SQLite persistence: services, status_log, alerts_log.

WAL mode so the daemon writing every poll interval never blocks a
``watchdog status`` reader. Retention: status rows older than 90 days are
pruned on startup — an uptime log is worthless if it eats the VPS disk.
"""

from __future__ import annotations

import sqlite3
import time
from datetime import datetime, timezone
from typing import Optional

RETENTION_DAYS = 90

_SCHEMA = """
CREATE TABLE IF NOT EXISTS services (
    name            TEXT PRIMARY KEY,
    kind            TEXT NOT NULL,
    target          TEXT NOT NULL,
    last_state      TEXT NOT NULL DEFAULT 'unknown',
    last_check_ts   REAL,
    last_latency_ms REAL,
    last_detail     TEXT,
    fails_in_a_row  INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS status_log (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    service    TEXT NOT NULL REFERENCES services(name),
    ts         REAL NOT NULL,
    state      TEXT NOT NULL,
    latency_ms REAL,
    detail     TEXT
);
CREATE INDEX IF NOT EXISTS idx_status_service_ts ON status_log (service, ts);

CREATE TABLE IF NOT EXISTS alerts_log (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    service    TEXT NOT NULL REFERENCES services(name),
    ts         REAL NOT NULL,
    kind       TEXT NOT NULL,   -- 'down' | 'recovery' | 'cert_warn'
    dedupe_key TEXT,            -- e.g. cert_warn uses 'YYYY-MM-DD'
    detail     TEXT,
    sent       INTEGER NOT NULL DEFAULT 0
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_alerts_dedupe
    ON alerts_log (service, kind, dedupe_key) WHERE dedupe_key IS NOT NULL;
"""


def utc_now() -> float:
    return time.time()


class Store:
    def __init__(self, path: str):
        self.conn = sqlite3.connect(path, timeout=10)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA synchronous=NORMAL")
        self.conn.executescript(_SCHEMA)
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    # -- services ----------------------------------------------------------

    def ensure_service(self, name: str, kind: str, target: str) -> None:
        self.conn.execute(
            "INSERT INTO services (name, kind, target) VALUES (?, ?, ?) "
            "ON CONFLICT(name) DO UPDATE SET kind=excluded.kind, target=excluded.target",
            (name, kind, target),
        )
        self.conn.commit()

    def get_service(self, name: str) -> Optional[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM services WHERE name = ?", (name,)
        ).fetchone()

    def record_check(
        self,
        name: str,
        state: str,
        latency_ms: Optional[float],
        detail: str,
        fails_in_a_row: int,
    ) -> None:
        ts = utc_now()
        with self.conn:
            self.conn.execute(
                "UPDATE services SET last_state=?, last_check_ts=?, last_latency_ms=?, "
                "last_detail=?, fails_in_a_row=? WHERE name=?",
                (state, ts, latency_ms, detail, fails_in_a_row, name),
            )
            self.conn.execute(
                "INSERT INTO status_log (service, ts, state, latency_ms, detail) "
                "VALUES (?, ?, ?, ?, ?)",
                (name, ts, state, latency_ms, detail),
            )

    # -- alerts ------------------------------------------------------------

    def alert_already_sent_today(self, name: str, kind: str, day: str) -> bool:
        """Dedupe key for daily cert warnings: one alert per service per day."""
        row = self.conn.execute(
            "SELECT 1 FROM alerts_log WHERE service=? AND kind=? AND dedupe_key=? LIMIT 1",
            (name, kind, day),
        ).fetchone()
        return row is not None

    def log_alert(self, name: str, kind: str, detail: str, sent: bool, dedupe_key: Optional[str] = None) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT OR IGNORE INTO alerts_log (service, ts, kind, dedupe_key, detail, sent) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (name, utc_now(), kind, dedupe_key, detail, int(sent)),
            )

    # -- reporting -----------------------------------------------------------

    def uptime_percent(self, name: str, window_seconds: float = 86400) -> Optional[float]:
        """% of checks in the last ``window_seconds`` that were up (or warn).

        Simple and honest: successes / total checks. A service checked every
        5 minutes has ~288 samples a day; that is a fine granularity for an
        availability indicator on a hobby stack.
        """
        cutoff = utc_now() - window_seconds
        row = self.conn.execute(
            "SELECT COUNT(*) AS total, "
            "SUM(CASE WHEN state IN ('up','warn') THEN 1 ELSE 0 END) AS ok "
            "FROM status_log WHERE service=? AND ts>=?",
            (name, cutoff),
        ).fetchone()
        if not row or not row["total"]:
            return None
        return 100.0 * row["ok"] / row["total"]

    def status_rows(self):
        return self.conn.execute(
            "SELECT * FROM services ORDER BY name"
        ).fetchall()

    def recent_checks(self, name: str, limit: int = 24) -> list[dict]:
        """Return up to ``limit`` most recent checks in chronological order."""
        rows = self.conn.execute(
            "SELECT ts, state, latency_ms, detail FROM status_log "
            "WHERE service=? ORDER BY ts DESC LIMIT ?",
            (name, limit),
        ).fetchall()
        return [dict(r) for r in reversed(rows)]

    # -- retention -----------------------------------------------------------

    def prune(self, retention_days: int = RETENTION_DAYS) -> int:
        """Delete status rows older than the retention window. Returns count."""
        cutoff = utc_now() - retention_days * 86400
        with self.conn:
            cur = self.conn.execute("DELETE FROM status_log WHERE ts < ?", (cutoff,))
        return cur.rowcount


def day_key(ts: Optional[float] = None) -> str:
    """UTC calendar day string used for daily-alert dedupe."""
    return datetime.fromtimestamp(ts or utc_now(), tz=timezone.utc).strftime("%Y-%m-%d")
