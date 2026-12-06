# watchdog

A self-hosted uptime watcher and Discord alert daemon in pure Python stdlib —
zero pip dependencies, one file of config, one SQLite database. Built for the
"my VPS services should tell me when they die" problem, without paying a
SaaS monitoring vendor or running a Prometheus/Grafana stack for four URLs.

For people monitoring services they own, it checks configured endpoints and
records their recent availability. It sends real network requests and can
post alerts to a Discord webhook. It is a small self-hosted monitor and cannot
establish the root cause of an outage.

Why stdlib-only: it installs on any box with Python 3.11+ and nothing else.
`apt install python3 && pipx install .` and you are done — no compiler
toolchain, no dependency resolution, no supply surface.

## What it does

- Polls HTTP, DNS, TCP and TLS-certificate checks on per-service intervals.
- Alerts on **state changes only** (down → Discord, recovery → Discord), never
  on every failed poll. Optional `fail_threshold` per service suppresses
  flapping: a service that blips once stays quiet until it fails N times in a
  row.
- Certificate checks go to a `warn` state when expiry is within `warn_days`
  and send **one** reminder per day, deduped in the database so a daemon
  restart cannot double-alert.
- Keeps a 90-day rolling status log in SQLite (WAL mode) and reports 24 h
  uptime percentages.

## Quickstart

Requires Python 3.11 or newer. From this project directory, first copy the example configuration and replace its public example targets with services you are authorised to monitor. The example performs real HTTP, DNS, TCP, and TLS network requests. Leave the webhook unset until you want Discord alerts; never put the webhook URL in a committed file.

On Windows PowerShell:

```powershell
Copy-Item .\config.example.toml .\config.toml
notepad .\config.toml
python -m watchdog --help
python -m watchdog check-once --config .\config.toml
python -m watchdog status --config .\config.toml
python -m watchdog status --config .\config.toml --json
python -m watchdog status --config .\config.toml --html .\status.html
python -m watchdog serve --config .\config.toml
```

The first check writes `watchdog.db` by default. `status` reads that local SQLite history and shows each service's state and recent uptime. Passing `--json` outputs machine-readable status, and `--html <path>` writes a static HTML status page. To run a **live real-time dashboard**, use `python -m watchdog serve --config .\config.toml` and open `http://127.0.0.1:8080` — it polls in the background, updates the UI automatically every 5 seconds, and includes a **Run Check Now** button. `check-once` can exit 1 when a service is down; read its status output before treating that as a program failure. Start the headless continuous monitor with `python -m watchdog run --config .\config.toml` and stop it with Ctrl+C. To enable alerts for that PowerShell session, set `$env:WATCHDOG_DISCORD_WEBHOOK` to your own Discord webhook URL before running checks. The webhook and monitored targets require network access.

On Linux/macOS:

```bash
pipx install .                    # or: python -m watchdog (from a clone)
cp config.example.toml config.toml
$EDITOR config.toml
export WATCHDOG_DISCORD_WEBHOOK='https://discord.com/api/webhooks/...'

python -m watchdog check-once --config config.toml   # one pass, cron-friendly
python -m watchdog status --config config.toml       # current state table
python -m watchdog status --config config.toml --html status.html
python -m watchdog run --config config.toml          # the daemon
```

`check-once` exits `0` when everything is up and `1` when anything is down,
so you can wire it into cron or CI without parsing output.

### systemd

`systemd/watchdog.service` runs as a dedicated non-root user, restarts on
crash, and reads the webhook secret from an `EnvironmentFile` so it never
lands in the config or the unit:

```bash
sudo useradd -r -s /usr/sbin/nologin watchdog
sudo cp systemd/watchdog.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now watchdog
```

## Architecture

```
watchdog/
  __main__.py     argparse CLI: run | check-once | status (--json, --html) | serve
  config.py       TOML load + validation (stdlib tomllib)
  scheduler.py    poll loop + the alert state machine (pure `decide()`)
  alerting.py     Discord webhook POST via urllib
  report.py       JSON + static/live HTML status page renderers
  server.py       stdlib ThreadingHTTPServer live dashboard (/, /api/status, /api/check)
  store.py        SQLite: services / status_log / alerts_log, WAL, 90-day prune
  checks/
    http.py       GET, status + latency, optional keyword-in-body assertion
    dns.py        hand-rolled DNS query over UDP (see below)
    tcp.py        socket connect with timeout
    cert.py       TLS handshake, notAfter -> up / warn / down
```

The design point worth stealing: **the state machine is a pure function**.
`decide(prev_state, result, threshold, ...) -> (new_state, alert_or_none)`
touches no I/O, so every transition — flapping suppression, recovery,
daily cert warnings, restart-silence — is unit-tested without sockets,
databases or Discord. The orchestrator around it is thin plumbing.

### The DNS check

`socket.getaddrinfo` always asks the *system* resolver, which caches
aggressively — useless for answering "has my record change propagated to
Cloudflare yet?". So `checks/dns.py` builds the DNS message by hand: the
12-byte header (`ID | FLAGS | QDCOUNT | ANCOUNT | NSCOUNT | ARCOUNT`), the
QNAME as length-prefixed labels, then `TYPE=A CLASS=IN`. It sends one UDP
datagram to a resolver named in the config (`1.1.1.1`, `8.8.8.8`, ...), and
parses the reply: verifies the transaction ID and QR bit, walks the question
section, follows compression pointers (`0b11xxxxxx`) through answer names,
and pulls the A records out. NXDOMAIN/SERVFAIL and malformed packets are
`down` with the reason attached. ~120 lines, RFC 1035 in the comments, and
the parser is tested against canned byte fixtures — no network needed.

### Status output

```
SERVICE               STATE  CHECK  TARGET                        LATENCY  24H UPTIME  DETAIL
------------------------------------------------------------------------------------------------
example-cert          UP     cert   example.com:443                   -      100.0%  82.3 days remaining
example-dns-cloudflare UP    dns    example.com                      8ms     100.0%  1.1.1.1: 104.18.27.120, 104.18.26.120
example-https-port    UP     tcp    example.com:443                 14ms     100.0%  connected to example.com:443
example-landing       DOWN   http   https://example.com             320ms     96.5%  HTTP 503
```

## Tests

```bash
python -m unittest discover -s tests            # offline, no network
WATCHDOG_NET_TESTS=1 python -m unittest discover -s tests   # include live probes
```

The offline suite covers the state machine, config validation, DNS packet
build/parse against canned bytes, cert expiry math, SQLite retention and
dedupe, and an end-to-end orchestrator pass with a stubbed check and fake
webhook poster.

## Contributing

Contributions are welcome! See [CONTRIBUTING.md](CONTRIBUTING.md) and our [Code of Conduct](CODE_OF_CONDUCT.md) for guidelines and starter issue ideas.

## License

This project is licensed under the [MIT License](LICENSE).
