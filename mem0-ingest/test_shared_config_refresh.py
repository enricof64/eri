# SPDX-License-Identifier: AGPL-3.0-only
"""`refresh_shared_config` must reach every module that uses the credentials.

The service code is split across modules. The eleven refreshed names (NC_*,
PAPERLESS_*, SIYUAN_*, AFFINE_*) are rebound once per cycle from the connection
registry; a source module that had copied one at import time (`from
ingest_core.config import PAPERLESS_URL`) would keep the environment value
forever and nothing would fail. They are therefore read as `config.<NAME>`.
"""
import sys
import unittest

from test_support import load_ingest

REFRESHED = ("NC_URL", "NC_USER", "NC_PASS", "NC_PATH", "PAPERLESS_URL", "PAPERLESS_TOKEN",
             "SIYUAN_URL", "SIYUAN_TOKEN", "AFFINE_URL", "AFFINE_TOKEN", "AFFINE_WS")


class TestSharedConfigRefresh(unittest.TestCase):

    def test_registry_values_reach_the_source_modules(self):
        mod = load_ingest(PAPERLESS_URL="http://env.example", PAPERLESS_TOKEN="env-token")
        registry = {"paperless": {"url": "http://registry.example", "token": "registry-token"},
                    "siyuan": {"url": "http://siyuan.example", "token": "s-token"},
                    "affine": {"url": "http://affine.example", "token": "a-token", "workspace_id": "ws1"}}
        mod.shared_config = lambda service: registry.get(service, {})
        mod.connections = lambda service: (
            [("owner", {"url": "http://nc.example", "user": "u", "password": "p", "path": "/x"})]
            if service == "nextcloud" else [])
        mod.refresh_shared_config()

        for source in ("paperless", "nextcloud", "affine", "notes"):
            module = sys.modules[f"ingest_core.sources.{source}"]
            self.assertNotIn("PAPERLESS_URL", vars(module), f"{source} holds a stale copy")
            for name in REFRESHED:
                self.assertNotIn(name, vars(module), f"{source} holds a stale copy of {name}")
        paperless = sys.modules["ingest_core.sources.paperless"]
        self.assertEqual(paperless.config.PAPERLESS_URL, "http://registry.example")
        self.assertEqual(paperless.config.PAPERLESS_TOKEN, "registry-token")
        # `import ingest` consumers (the backfill scripts) read the live value too.
        self.assertEqual(mod.PAPERLESS_URL, "http://registry.example")
        self.assertEqual(mod.NC_URL, "http://nc.example")
        self.assertEqual(mod.AFFINE_WS, "ws1")

    def test_an_empty_registry_keeps_the_environment_values(self):
        mod = load_ingest(PAPERLESS_URL="http://env.example", PAPERLESS_TOKEN="env-token")
        mod.shared_config = lambda service: {}
        mod.connections = lambda service: []
        mod.refresh_shared_config()
        self.assertEqual(mod.PAPERLESS_URL, "http://env.example")
        self.assertEqual(mod.PAPERLESS_TOKEN, "env-token")


if __name__ == "__main__":
    unittest.main()
