# Contributing to watchdog

Thanks for helping improve **watchdog**! This project stays deliberately **Python stdlib-only** (zero external runtime or test dependencies) so anyone can drop it onto a server or laptop and run it immediately.

## Development Setup

Requires Python 3.11+.

```bash
git clone https://github.com/cygnus25/uptime-watcher.git
cd uptime-watcher
python -m unittest discover -s tests -v
```

To run live network tests as well:

```bash
WATCHDOG_NET_TESTS=1 python -m unittest discover -s tests -v
```

## Design Rules

1. **Zero external dependencies:** Keep `dependencies = []` in `pyproject.toml`. Use Python's standard library (`urllib`, `socket`, `ssl`, `sqlite3`, `tomllib`, `argparse`, `unittest`).
2. **Pure state-machine logic:** Keep alert decisions inside `watchdog/scheduler.py`'s `decide()` so transitions can be unit-tested without sockets or databases.
3. **Never commit secrets or local databases:** Keep `config.toml`, webhook URLs, and `*.db` files out of Git.

## Good First Issue Ideas

- Add Slack / Microsoft Teams / generic JSON webhook formatters in `watchdog/alerting.py`.
- Support `AAAA` (IPv6) records in `watchdog/checks/dns.py`.
- Add CSV export alongside `--json` and `--html` in `watchdog/report.py`.
- Add response body regex matching to `watchdog/checks/http.py`.

## Pull Request Checklist

- [ ] All offline tests pass (`python -m unittest discover -s tests -v`).
- [ ] No external third-party packages added.
- [ ] New checks or CLI flags include unit tests and updated `README.md` examples.
