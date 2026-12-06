"""CLI entry point: ``python -m watchdog`` or the ``watchdog`` console script.

Subcommands:
  run         daemon loop (Ctrl-C / SIGTERM to stop)
  check-once  poll everything once and exit; 0 = all up, 1 = anything down
  status      table of current state + 24h uptime % per service
"""

from __future__ import annotations

import argparse
import logging
import sys

from pathlib import Path

from . import __version__
from .config import ConfigError, load_config
from .report import build_status_payload, render_html, render_json
from .scheduler import check_once, run_daemon
from .server import serve_forever
from .store import Store


def _fmt_state(state: str) -> str:
    return {"up": "UP", "down": "DOWN", "warn": "WARN", "unknown": "?"}.get(state, state)


def cmd_status(cfg, as_json: bool = False, html_path: str | None = None) -> int:
    store = Store(cfg.db_path)
    try:
        rows = store.status_rows()
        if as_json or html_path:
            payload = build_status_payload(store)
            if html_path:
                out = Path(html_path)
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_text(render_html(payload), encoding="utf-8")
                if not as_json:
                    print(f"wrote HTML status report to {out}")
            if as_json:
                print(render_json(payload))
            return 1 if payload["overall_status"] == "outage" else 0

        if not rows:
            print("no services recorded yet — run `watchdog check-once` first")
            return 0
        name_w = max(len(r["name"]) for r in rows)
        name_w = max(name_w, len("SERVICE"))
        header = f"{'SERVICE':<{name_w}}  {'STATE':<5}  {'CHECK':<5}  {'TARGET':<28}  {'LATENCY':>8}  {'24H UPTIME':>10}  DETAIL"
        print(header)
        print("-" * len(header))
        any_down = False
        for r in rows:
            up = store.uptime_percent(r["name"])
            up_s = f"{up:.1f}%" if up is not None else "n/a"
            lat = f"{r['last_latency_ms']:.0f}ms" if r["last_latency_ms"] is not None else "-"
            detail = (r["last_detail"] or "")[:48]
            if r["last_state"] == "down":
                any_down = True
            print(f"{r['name']:<{name_w}}  {_fmt_state(r['last_state']):<5}  {r['kind']:<5}  "
                  f"{r['target']:<28.28}  {lat:>8}  {up_s:>10}  {detail}")
        return 1 if any_down else 0
    finally:
        store.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="watchdog",
        description="Self-hosted uptime watcher with Discord alerts. Stdlib only.",
    )
    parser.add_argument("--version", action="version", version=f"watchdog {__version__}")
    parser.add_argument("-v", "--verbose", action="store_true", help="debug logging")
    sub = parser.add_subparsers(dest="command", required=True)

    def common(p):
        p.add_argument("--config", "-c", default="config.toml", help="path to config TOML")

    p_run = sub.add_parser("run", help="run the daemon loop")
    common(p_run)
    p_once = sub.add_parser("check-once", help="poll every service once and exit (cron friendly)")
    common(p_once)
    p_status = sub.add_parser("status", help="print current state + 24h uptime per service")
    common(p_status)
    p_status.add_argument("--json", action="store_true", help="output status as JSON")
    p_status.add_argument("--html", metavar="PATH", help="write a static HTML status page to PATH")

    p_serve = sub.add_parser("serve", help="serve a live real-time HTML status dashboard")
    common(p_serve)
    p_serve.add_argument("--host", default="127.0.0.1", help="bind host (default: 127.0.0.1)")
    p_serve.add_argument("--port", "-p", type=int, default=8080, help="bind port (default: 8080)")
    p_serve.add_argument("--refresh", type=int, default=5, help="browser refresh interval in seconds (default: 5)")
    p_serve.add_argument("--no-poll", action="store_true", help="serve DB read-only without background polling")

    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
    )

    try:
        cfg = load_config(args.config)
    except ConfigError as exc:
        print(f"config error: {exc}", file=sys.stderr)
        return 2

    if args.command == "run":
        run_daemon(cfg)
        return 0
    if args.command == "check-once":
        results = check_once(cfg)
        down = [n for n, r in results.items() if r.state == "down"]
        for name, r in sorted(results.items()):
            print(f"{name:<20} {_fmt_state(r.state):<5} {r.detail}")
        if down:
            print(f"{len(down)} service(s) down", file=sys.stderr)
            return 1
        return 0
    if args.command == "status":
        return cmd_status(cfg, as_json=args.json, html_path=args.html)
    if args.command == "serve":
        serve_forever(
            cfg,
            host=args.host,
            port=args.port,
            refresh_seconds=args.refresh,
            poll=not args.no_poll,
        )
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
