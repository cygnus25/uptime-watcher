"""Stdlib live HTTP status dashboard and optional background poller."""

from __future__ import annotations

import json
import logging
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .config import Config
from .report import build_status_payload, render_html, render_json
from .scheduler import check_once, run_daemon
from .store import Store

log = logging.getLogger("watchdog.server")


def create_server(
    cfg: Config,
    host: str = "127.0.0.1",
    port: int = 8080,
    refresh_seconds: int = 5,
    allow_check_trigger: bool = True,
) -> ThreadingHTTPServer:
    """Create a ThreadingHTTPServer serving the live status UI and JSON API."""
    check_lock = threading.Lock()

    class StatusHandler(BaseHTTPRequestHandler):
        def _send(self, status: int, content_type: str, body: bytes) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802
            path = self.path.split("?", 1)[0]
            if path == "/healthz":
                self._send(
                    HTTPStatus.OK,
                    "application/json; charset=utf-8",
                    json.dumps({"ok": True}).encode("utf-8"),
                )
                return

            if path not in ("/", "/api/status"):
                self._send(HTTPStatus.NOT_FOUND, "text/plain; charset=utf-8", b"Not Found")
                return

            store = Store(cfg.db_path)
            try:
                payload = build_status_payload(store)
            finally:
                store.close()

            if path == "/api/status":
                self._send(
                    HTTPStatus.OK,
                    "application/json; charset=utf-8",
                    render_json(payload).encode("utf-8"),
                )
                return

            doc = render_html(
                payload,
                live_api="/api/status",
                refresh_seconds=refresh_seconds,
                can_trigger_check=allow_check_trigger,
            )
            self._send(HTTPStatus.OK, "text/html; charset=utf-8", doc.encode("utf-8"))

        def do_POST(self) -> None:  # noqa: N802
            path = self.path.split("?", 1)[0]
            if path != "/api/check" or not allow_check_trigger:
                self._send(HTTPStatus.NOT_FOUND, "text/plain; charset=utf-8", b"Not Found")
                return

            with check_lock:
                check_once(cfg)
                store = Store(cfg.db_path)
                try:
                    payload = build_status_payload(store)
                finally:
                    store.close()

            self._send(
                HTTPStatus.OK,
                "application/json; charset=utf-8",
                render_json(payload).encode("utf-8"),
            )

        def log_message(self, format: str, *args) -> None:
            log.debug("http %s - %s", self.address_string(), format % args)

    return ThreadingHTTPServer((host, port), StatusHandler)


def serve_forever(
    cfg: Config,
    host: str = "127.0.0.1",
    port: int = 8080,
    refresh_seconds: int = 5,
    poll: bool = True,
) -> None:
    """Serve the live status dashboard, optionally running the monitor loop in parallel."""
    stop_event = threading.Event()
    poller: threading.Thread | None = None
    if poll:
        poller = threading.Thread(
            target=run_daemon,
            args=(cfg,),
            kwargs={"stop_event": stop_event},
            name="watchdog-poller",
            daemon=True,
        )
        poller.start()

    server = create_server(
        cfg,
        host=host,
        port=port,
        refresh_seconds=refresh_seconds,
        allow_check_trigger=poll,
    )
    actual_host, actual_port = server.server_address[:2]
    print(f"watchdog live dashboard listening on http://{actual_host}:{actual_port} (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop_event.set()
        server.shutdown()
        server.server_close()
        if poller is not None:
            poller.join(timeout=5.0)
