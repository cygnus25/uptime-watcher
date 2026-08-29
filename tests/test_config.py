"""Config validation: kind inference, required fields, env override, dupes."""

import os
import tempfile
import unittest

from watchdog.config import ConfigError, WEBHOOK_ENV, load_config

GOOD = """
db_path = "x.db"
[[services]]
name = "web"
url = "https://example.com"
[[services]]
name = "ns"
domain = "example.com"
resolver = "1.1.1.1"
[[services]]
name = "db"
host = "db.example.com"
port = 5432
[[services]]
name = "cert"
host = "secure.example.com"
warn_days = 30
"""


def write(toml: str) -> str:
    fd, path = tempfile.mkstemp(suffix=".toml")
    with os.fdopen(fd, "w") as fh:
        fh.write(toml)
    return path


class TestConfig(unittest.TestCase):
    def setUp(self):
        os.environ.pop(WEBHOOK_ENV, None)
        self.addCleanup(os.environ.pop, WEBHOOK_ENV, None)

    def load(self, toml: str):
        path = write(toml)
        self.addCleanup(os.unlink, path)
        return load_config(path)

    def test_kind_inference(self):
        cfg = self.load(GOOD)
        kinds = {s.name: s.kind for s in cfg.services}
        self.assertEqual(kinds, {"web": "http", "ns": "dns", "db": "tcp", "cert": "cert"})
        cert_svc = next(s for s in cfg.services if s.name == "cert")
        self.assertEqual(cert_svc.warn_days, 30)
        self.assertEqual(cert_svc.cert_port, 443)  # default when port omitted
        tcp_svc = next(s for s in cfg.services if s.name == "db")
        self.assertEqual(tcp_svc.target, "db.example.com:5432")

    def test_missing_name(self):
        with self.assertRaises(ConfigError):
            self.load('[[services]]\nurl = "https://x"\n')

    def test_no_target_key(self):
        with self.assertRaises(ConfigError):
            self.load('[[services]]\nname = "ghost"\n')

    def test_dns_requires_resolver(self):
        with self.assertRaises(ConfigError):
            self.load('[[services]]\nname = "ns"\ndomain = "example.com"\n')

    def test_empty_services_rejected(self):
        with self.assertRaises(ConfigError):
            self.load('db_path = "x.db"\n')

    def test_duplicate_names_rejected(self):
        with self.assertRaises(ConfigError):
            self.load('[[services]]\nname = "a"\nurl = "https://1"\n'
                      '[[services]]\nname = "a"\nurl = "https://2"\n')

    def test_bad_interval_rejected(self):
        with self.assertRaises(ConfigError):
            self.load('[[services]]\nname = "a"\nurl = "https://x"\ninterval_seconds = 0\n')

    def test_invalid_toml(self):
        with self.assertRaises(ConfigError):
            self.load("this is = = not toml")

    def test_missing_file(self):
        with self.assertRaises(ConfigError):
            load_config("/nonexistent/watchdog-config.toml")

    def test_env_overrides_webhook(self):
        os.environ[WEBHOOK_ENV] = "https://discord.test/from-env"
        cfg = self.load(GOOD)
        self.assertEqual(cfg.discord_webhook_url, "https://discord.test/from-env")

    def test_config_webhook_used_when_env_unset(self):
        cfg = self.load('discord_webhook_url = "https://discord.test/from-file"\n' + GOOD)
        self.assertEqual(cfg.discord_webhook_url, "https://discord.test/from-file")


if __name__ == "__main__":
    unittest.main()
