"""Config loading and validation.

Format: TOML (stdlib ``tomllib`` on Python 3.11+). No YAML, no third-party
parsers — the whole project is stdlib-only so it drops onto a cheap VPS with
nothing but ``apt install python3``.

A config looks like::

    db_path = "watchdog.db"
    poll_interval = 30            # scheduler tick, seconds
    discord_webhook_url = ""      # or set env WATCHDOG_DISCORD_WEBHOOK
    alert_on_recovery = true

    [[services]]
    name = "landing"
    url = "https://example.com"
    keyword = "Example Domain"    # optional: fail if missing from body
    interval_seconds = 60
    timeout_seconds = 10
    fail_threshold = 2            # optional: alert only after N consecutive fails
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from typing import List, Optional

WEBHOOK_ENV = "WATCHDOG_DISCORD_WEBHOOK"


class ConfigError(Exception):
    """Raised for any invalid or missing configuration."""


@dataclass
class ServiceConfig:
    name: str
    kind: str  # "http" | "dns" | "tcp" | "cert"
    interval_seconds: int = 60
    timeout_seconds: float = 10.0
    fail_threshold: int = 1

    # http
    url: Optional[str] = None
    keyword: Optional[str] = None

    # dns
    domain: Optional[str] = None
    resolver: Optional[str] = None  # e.g. "1.1.1.1"

    # tcp
    host: Optional[str] = None
    port: Optional[int] = None

    # cert
    warn_days: int = 14
    cert_host: Optional[str] = None
    cert_port: int = 443

    @property
    def target(self) -> str:
        """Human-readable target for alerts and the status table."""
        return {
            "http": self.url or "",
            "dns": self.domain or "",
            "tcp": f"{self.host}:{self.port}",
            "cert": f"{self.cert_host}:{self.cert_port}",
        }[self.kind]


@dataclass
class Config:
    db_path: str = "watchdog.db"
    poll_interval: int = 30
    discord_webhook_url: str = ""
    alert_on_recovery: bool = True
    services: List[ServiceConfig] = field(default_factory=list)


def _service_from_raw(raw: dict, index: int) -> ServiceConfig:
    if not isinstance(raw, dict):
        raise ConfigError(f"services[{index}] must be a table")

    name = raw.get("name")
    if not name or not isinstance(name, str):
        raise ConfigError(f"services[{index}]: 'name' is required")

    # Check kind: explicit `type` wins; otherwise infer from whichever
    # target key is present (spec: url=http, domain=dns, host+port=tcp,
    # host alone=cert). Use `type = "cert"` with a port for non-443 certs.
    explicit = raw.get("type")
    if explicit is not None:
        if explicit not in ("http", "dns", "tcp", "cert"):
            raise ConfigError(f"service '{name}': type must be http/dns/tcp/cert")
        kind = explicit
    elif "url" in raw:
        kind = "http"
    elif "domain" in raw:
        kind = "dns"
    elif "port" in raw:
        kind = "tcp"
    elif "host" in raw:
        kind = "cert"
    else:
        raise ConfigError(
            f"service '{name}': needs one of url / domain / host+port / host (cert)"
        )
    if "type" in raw:
        raw = {k: v for k, v in raw.items() if k != "type"}

    for key in ("interval_seconds", "timeout_seconds", "fail_threshold", "warn_days"):
        if key in raw and not isinstance(raw[key], (int, float)):
            raise ConfigError(f"service '{name}': {key} must be a number")

    if kind == "dns" and not raw.get("resolver"):
        raise ConfigError(f"service '{name}' (dns): 'resolver' is required, e.g. \"1.1.1.1\"")

    try:
        svc = ServiceConfig(
            name=name,
            kind=kind,
            interval_seconds=int(raw.get("interval_seconds", 60)),
            timeout_seconds=float(raw.get("timeout_seconds", 10)),
            fail_threshold=int(raw.get("fail_threshold", 1)),
            url=raw.get("url"),
            keyword=raw.get("keyword"),
            domain=raw.get("domain"),
            resolver=raw.get("resolver"),
            host=raw.get("host"),
            port=raw.get("port"),
            warn_days=int(raw.get("warn_days", 14)),
            cert_host=raw.get("host"),
            cert_port=int(raw.get("port", 443)),
        )
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"service '{name}': {exc}") from exc

    if svc.interval_seconds < 1:
        raise ConfigError(f"service '{name}': interval_seconds must be >= 1")
    if svc.timeout_seconds <= 0:
        raise ConfigError(f"service '{name}': timeout_seconds must be > 0")
    if svc.fail_threshold < 1:
        raise ConfigError(f"service '{name}': fail_threshold must be >= 1")
    if kind == "tcp" and (svc.port is None or not (1 <= svc.port <= 65535)):
        raise ConfigError(f"service '{name}': tcp check needs a port in 1..65535")
    if kind == "cert" and not svc.cert_host:
        raise ConfigError(f"service '{name}': cert check needs a host")
    return svc


def load_config(path: str) -> Config:
    try:
        with open(path, "rb") as fh:
            raw = tomllib.load(fh)
    except FileNotFoundError:
        raise ConfigError(f"config file not found: {path}")
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"invalid TOML in {path}: {exc}")

    services_raw = raw.get("services", [])
    if not isinstance(services_raw, list):
        raise ConfigError("'services' must be a list of [[services]] tables")

    cfg = Config(
        db_path=str(raw.get("db_path", "watchdog.db")),
        poll_interval=int(raw.get("poll_interval", 30)),
        discord_webhook_url=str(raw.get("discord_webhook_url", "")),
        alert_on_recovery=bool(raw.get("alert_on_recovery", True)),
        services=[_service_from_raw(s, i) for i, s in enumerate(services_raw)],
    )

    # Env override so the webhook secret can live outside the config file
    # (systemd EnvironmentFile, docker -e, etc).
    env_hook = os.environ.get(WEBHOOK_ENV, "").strip()
    if env_hook:
        cfg.discord_webhook_url = env_hook

    if not cfg.services:
        raise ConfigError("no services defined")
    names = [s.name for s in cfg.services]
    dupes = {n for n in names if names.count(n) > 1}
    if dupes:
        raise ConfigError(f"duplicate service names: {', '.join(sorted(dupes))}")
    return cfg
