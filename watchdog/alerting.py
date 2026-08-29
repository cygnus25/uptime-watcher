"""Discord webhook alerting via urllib — no requests, no deps.

Discord's incoming-webhook endpoint accepts a JSON POST with a ``content``
(or ``username``/``avatar_url`` override). We send plain text with a little
emoji signalling because that is what you actually read in a channel at 3am.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request

MAX_CONTENT = 1900  # Discord caps at 2000; leave room for truncation markers


def post_webhook(url: str, text: str, timeout: float = 10.0) -> bool:
    """POST ``text`` to a Discord webhook. True on 2xx, False otherwise.

    A failed alert must never crash the scheduler — we log-and-continue; the
    alert is still recorded in alerts_log with sent=0 for the postmortem.
    """
    if not url:
        return False
    payload = json.dumps({"content": text[:MAX_CONTENT]}).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        headers={"Content-Type": "application/json", "User-Agent": "watchdog/0.1"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return 200 <= resp.status < 300
    except (urllib.error.URLError, OSError):
        return False


# -- message formatting -------------------------------------------------------

def down_message(name: str, target: str, detail: str, consecutive: int) -> str:
    flap = f" (failure #{consecutive})" if consecutive > 1 else ""
    return f":red_circle: **{name}** is DOWN{flap}\n`{target}`\n{detail}"


def recovery_message(name: str, target: str, detail: str, downtime_seconds: float | None) -> str:
    dur = ""
    if downtime_seconds is not None:
        mins = downtime_seconds / 60
        dur = f" — down for {mins:.1f} min" if mins < 120 else f" — down for {mins/60:.1f} h"
    return f":white_check_mark: **{name}** is back UP{dur}\n`{target}`\n{detail}"


def cert_warning_message(name: str, target: str, detail: str) -> str:
    return f":warning: **{name}** certificate expiring soon\n`{target}`\n{detail}"
