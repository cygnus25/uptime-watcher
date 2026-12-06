"""JSON and self-contained HTML status page formatters."""

from __future__ import annotations

import html
import json
from datetime import datetime, timezone
from typing import Any

from .store import Store


def build_status_payload(store: Store, history_limit: int = 24) -> dict[str, Any]:
    """Collect current service states, 24h uptime, and recent check history."""
    rows = store.status_rows()
    services: list[dict[str, Any]] = []
    states: list[str] = []

    for r in rows:
        name = r["name"]
        state = r["last_state"]
        states.append(state)
        uptime = store.uptime_percent(name)
        recent = store.recent_checks(name, limit=history_limit)
        last_checked = (
            datetime.fromtimestamp(r["last_check_ts"], tz=timezone.utc).isoformat()
            if r["last_check_ts"] is not None
            else None
        )
        services.append(
            {
                "name": name,
                "state": state,
                "kind": r["kind"],
                "target": r["target"],
                "latency_ms": round(r["last_latency_ms"], 1) if r["last_latency_ms"] is not None else None,
                "uptime_24h_percent": round(uptime, 2) if uptime is not None else None,
                "last_checked_utc": last_checked,
                "detail": r["last_detail"] or "",
                "recent_checks": [
                    {
                        "state": c["state"],
                        "latency_ms": round(c["latency_ms"], 1) if c["latency_ms"] is not None else None,
                        "ts_utc": datetime.fromtimestamp(c["ts"], tz=timezone.utc).isoformat(),
                    }
                    for c in recent
                ],
            }
        )

    if not services:
        overall = "unknown"
    elif "down" in states:
        overall = "outage"
    elif "warn" in states:
        overall = "degraded"
    else:
        overall = "operational"

    return {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "overall_status": overall,
        "service_count": len(services),
        "services": services,
    }


def render_json(payload: dict[str, Any]) -> str:
    """Serialize a status payload to pretty-printed JSON."""
    return json.dumps(payload, indent=2)


def render_html(
    payload: dict[str, Any],
    title: str = "Watchdog Status",
    live_api: str | None = None,
    refresh_seconds: int = 5,
    can_trigger_check: bool = False,
) -> str:
    """Render a zero-dependency, self-contained HTML status page."""
    overall = payload.get("overall_status", "unknown")
    banner_map = {
        "operational": ("All Systems Operational", "#16a34a", "#052e16"),
        "degraded": ("Certificate / Service Warning", "#d97706", "#451a03"),
        "outage": ("Service Disruption Detected", "#dc2626", "#450a0a"),
        "unknown": ("No Check Data Recorded Yet", "#64748b", "#0f172a"),
    }
    banner_text, accent, banner_bg = banner_map.get(overall, banner_map["unknown"])
    generated = html.escape(str(payload.get("generated_at_utc", "")))
    safe_title = html.escape(title)

    cards_html: list[str] = []
    for svc in payload.get("services", []):
        state = svc["state"]
        badge_cls = f"badge-{html.escape(state)}"
        uptime = f"{svc['uptime_24h_percent']:.1f}%" if svc["uptime_24h_percent"] is not None else "n/a"
        latency = f"{svc['latency_ms']:.0f} ms" if svc["latency_ms"] is not None else "-"
        bars = []
        for item in svc.get("recent_checks", []):
            st = html.escape(item["state"])
            tip = html.escape(f"{item['ts_utc']} — {item['state']}")
            bars.append(f'<span class="tick tick-{st}" title="{tip}"></span>')
        if not bars:
            bars.append('<span class="no-history">No history</span>')

        cards_html.append(
            f"""
            <article class="card">
              <div class="card-head">
                <div>
                  <h2>{html.escape(svc["name"])}</h2>
                  <p class="meta">{html.escape(svc["kind"].upper())} · <code>{html.escape(svc["target"])}</code></p>
                </div>
                <span class="badge {badge_cls}">{html.escape(state.upper())}</span>
              </div>
              <div class="metrics">
                <span><strong>24h Uptime:</strong> {html.escape(uptime)}</span>
                <span><strong>Latency:</strong> {html.escape(latency)}</span>
              </div>
              <div class="ticks" aria-label="Recent checks">{''.join(bars)}</div>
              <p class="detail">{html.escape(svc["detail"])}</p>
            </article>
            """
        )

    body_content = "\n".join(cards_html) if cards_html else '<p class="empty">Run <code>watchdog check-once</code> first to populate service checks.</p>'

    live_controls = ""
    live_script = ""
    if live_api:
        check_btn = (
            '<button id="check-now" type="button" class="btn">Run Check Now</button>'
            if can_trigger_check
            else ""
        )
        live_controls = f"""
        <div class="live-bar">
          <span class="live-pill"><span class="dot"></span> LIVE · every {int(refresh_seconds)}s</span>
          {check_btn}
        </div>
        """
        live_script = f"""
  <script>
    (function () {{
      const API_URL = {json.dumps(live_api)};
      const INTERVAL_MS = {max(1, int(refresh_seconds))} * 1000;
      const BANNERS = {{
        operational: ["All Systems Operational", "#16a34a", "#052e16"],
        degraded: ["Certificate / Service Warning", "#d97706", "#451a03"],
        outage: ["Service Disruption Detected", "#dc2626", "#450a0a"],
        unknown: ["No Check Data Recorded Yet", "#64748b", "#0f172a"]
      }};

      const bannerEl = document.getElementById("banner");
      const gridEl = document.getElementById("grid");
      const subEl = document.getElementById("generated-at");
      const checkBtn = document.getElementById("check-now");

      function renderPayload(data) {{
        const info = BANNERS[data.overall_status] || BANNERS.unknown;
        bannerEl.textContent = info[0];
        bannerEl.style.borderColor = info[1];
        bannerEl.style.background = info[2];
        subEl.textContent = "Updated " + new Date(data.generated_at_utc).toLocaleTimeString() + " · Powered by watchdog (Python stdlib)";

        gridEl.textContent = "";
        if (!data.services || data.services.length === 0) {{
          const p = document.createElement("p");
          p.className = "empty";
          p.textContent = "Waiting for first check results...";
          gridEl.appendChild(p);
          return;
        }}

        for (const svc of data.services) {{
          const card = document.createElement("article");
          card.className = "card";

          const head = document.createElement("div");
          head.className = "card-head";

          const left = document.createElement("div");
          const h2 = document.createElement("h2");
          h2.textContent = svc.name;
          const meta = document.createElement("p");
          meta.className = "meta";
          meta.append(document.createTextNode(svc.kind.toUpperCase() + " · "));
          const code = document.createElement("code");
          code.textContent = svc.target;
          meta.appendChild(code);
          left.append(h2, meta);

          const badge = document.createElement("span");
          badge.className = "badge badge-" + svc.state;
          badge.textContent = svc.state.toUpperCase();
          head.append(left, badge);

          const metrics = document.createElement("div");
          metrics.className = "metrics";
          const mUp = document.createElement("span");
          const bUp = document.createElement("strong");
          bUp.textContent = "24h Uptime: ";
          mUp.append(bUp, document.createTextNode(svc.uptime_24h_percent !== null ? svc.uptime_24h_percent.toFixed(1) + "%" : "n/a"));

          const mLat = document.createElement("span");
          const bLat = document.createElement("strong");
          bLat.textContent = "Latency: ";
          mLat.append(bLat, document.createTextNode(svc.latency_ms !== null ? Math.round(svc.latency_ms) + " ms" : "-"));
          metrics.append(mUp, mLat);

          const ticks = document.createElement("div");
          ticks.className = "ticks";
          ticks.setAttribute("aria-label", "Recent checks");
          if (svc.recent_checks && svc.recent_checks.length > 0) {{
            for (const item of svc.recent_checks) {{
              const tick = document.createElement("span");
              tick.className = "tick tick-" + item.state;
              tick.title = item.ts_utc + " — " + item.state;
              ticks.appendChild(tick);
            }}
          }} else {{
            const none = document.createElement("span");
            none.className = "no-history";
            none.textContent = "No history";
            ticks.appendChild(none);
          }}

          const detail = document.createElement("p");
          detail.className = "detail";
          detail.textContent = svc.detail || "";

          card.append(head, metrics, ticks, detail);
          gridEl.appendChild(card);
        }}
      }}

      async function refresh() {{
        try {{
          const res = await fetch(API_URL, {{ cache: "no-store" }});
          if (res.ok) {{
            renderPayload(await res.json());
          }}
        }} catch (_err) {{}}
      }}

      if (checkBtn) {{
        checkBtn.addEventListener("click", async () => {{
          checkBtn.disabled = true;
          checkBtn.textContent = "Checking...";
          try {{
            const res = await fetch("/api/check", {{ method: "POST" }});
            if (res.ok) {{
              renderPayload(await res.json());
            }}
          }} finally {{
            checkBtn.disabled = false;
            checkBtn.textContent = "Run Check Now";
          }}
        }});
      }}

      setInterval(refresh, INTERVAL_MS);
    }})();
  </script>
        """

    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{safe_title}</title>
  <style>
    :root {{ color-scheme: dark; }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
      background: #0b1120;
      color: #e2e8f0;
      line-height: 1.5;
      padding: 2rem 1rem;
    }}
    .wrap {{ max-width: 860px; margin: 0 auto; }}
    header {{ display: flex; justify-content: space-between; align-items: flex-start; gap: 1rem; flex-wrap: wrap; margin-bottom: 1.5rem; }}
    h1 {{ margin: 0 0 0.25rem; font-size: 1.75rem; }}
    .sub {{ color: #94a3b8; font-size: 0.9rem; margin: 0; }}
    .live-bar {{ display: flex; align-items: center; gap: 0.65rem; }}
    .live-pill {{
      display: inline-flex; align-items: center; gap: 0.4rem;
      background: #052e16; border: 1px solid #16a34a; color: #86efac;
      padding: 0.25rem 0.65rem; border-radius: 999px; font-size: 0.78rem; font-weight: 600;
    }}
    .dot {{
      width: 8px; height: 8px; border-radius: 50%; background: #22c55e;
      animation: pulse 1.6s infinite ease-in-out;
    }}
    @keyframes pulse {{ 0%, 100% {{ opacity: 1; }} 50% {{ opacity: 0.35; }} }}
    .btn {{
      background: #1e293b; color: #e2e8f0; border: 1px solid #334155;
      border-radius: 8px; padding: 0.35rem 0.75rem; font-size: 0.82rem; font-weight: 600;
      cursor: pointer;
    }}
    .btn:hover {{ background: #334155; }}
    .btn:disabled {{ opacity: 0.6; cursor: wait; }}
    .banner {{
      border: 1px solid {accent};
      background: {banner_bg};
      border-radius: 10px;
      padding: 1rem 1.25rem;
      margin-bottom: 1.5rem;
      font-weight: 600;
    }}
    .grid {{ display: grid; gap: 1rem; }}
    .card {{
      background: #111827;
      border: 1px solid #1f2937;
      border-radius: 10px;
      padding: 1rem 1.25rem;
    }}
    .card-head {{ display: flex; justify-content: space-between; align-items: flex-start; gap: 1rem; }}
    h2 {{ margin: 0; font-size: 1.1rem; }}
    .meta {{ margin: 0.2rem 0 0; color: #94a3b8; font-size: 0.85rem; }}
    code {{ background: #1e293b; padding: 0.1rem 0.35rem; border-radius: 4px; }}
    .badge {{
      padding: 0.2rem 0.6rem;
      border-radius: 999px;
      font-size: 0.75rem;
      font-weight: 700;
      letter-spacing: 0.04em;
    }}
    .badge-up {{ background: #14532d; color: #86efac; }}
    .badge-warn {{ background: #78350f; color: #fde68a; }}
    .badge-down {{ background: #7f1d1d; color: #fca5a5; }}
    .badge-unknown {{ background: #334155; color: #cbd5e1; }}
    .metrics {{ display: flex; gap: 1.5rem; margin: 0.75rem 0 0.5rem; font-size: 0.9rem; color: #cbd5e1; }}
    .ticks {{ display: flex; gap: 4px; align-items: center; margin: 0.5rem 0; height: 20px; }}
    .tick {{ width: 8px; height: 18px; border-radius: 3px; display: inline-block; }}
    .tick-up {{ background: #22c55e; }}
    .tick-warn {{ background: #f59e0b; }}
    .tick-down {{ background: #ef4444; }}
    .tick-unknown {{ background: #475569; }}
    .no-history, .empty {{ color: #94a3b8; font-size: 0.85rem; }}
    .detail {{ margin: 0.4rem 0 0; color: #94a3b8; font-size: 0.85rem; }}
    footer {{ margin-top: 2rem; color: #64748b; font-size: 0.8rem; text-align: center; }}
  </style>
</head>
<body>
  <main class="wrap">
    <header>
      <div>
        <h1>{safe_title}</h1>
        <p id="generated-at" class="sub">Generated at {generated} · Powered by watchdog (Python stdlib)</p>
      </div>
      {live_controls}
    </header>
    <div id="banner" class="banner">{html.escape(banner_text)}</div>
    <section id="grid" class="grid">
      {body_content}
    </section>
    <footer>Zero-dependency self-hosted uptime monitor</footer>
  </main>
  {live_script}
</body>
</html>
"""
