# SPDX-License-Identifier: AGPL-3.0-only
"""E-mail connector: presets, validation, multi-account helpers. Offline."""

import asyncio
import sys
import unittest
from pathlib import Path

_PACKAGES = Path(__file__).resolve().parents[2]
if str(_PACKAGES) not in sys.path:
    sys.path.insert(0, str(_PACKAGES))

from brain_core.connectors import registry  # noqa: E402
from brain_core.connectors.email import Email, preset_for  # noqa: E402


class TestEmail(unittest.TestCase):
    def test_meta(self):
        m = registry.CONNECTORS["email"]
        self.assertTrue(m["multi"])
        self.assertEqual(m["exclusive"], ["default"])
        self.assertTrue(registry.is_secret("email", "password"))
        self.assertEqual(sorted(registry.missing_required("email", {})), ["Indirizzo", "Password per le app"])
        self.assertTrue(registry.is_multi("email"))
        self.assertFalse(registry.is_multi("mealie"))

    def test_gmail_preset(self):
        r = Email().resolve({"address": "x@gmail.com", "password": "p"})
        self.assertEqual((r["imap_host"], r["imap_port"], r["imap_security"]), ("imap.gmail.com", 993, "tls"))
        self.assertEqual((r["smtp_host"], r["smtp_port"], r["smtp_security"]), ("smtp.gmail.com", 465, "tls"))
        self.assertEqual(r["login"], "x@gmail.com")
        self.assertEqual(r["sent_folder"], "[Gmail]/Sent Mail")
        self.assertFalse(r["default"])
        self.assertEqual(preset_for("a@unknown.example"), ("", {}))

    def test_typed_values_win_and_starttls(self):
        r = Email().resolve({"address": "x@gmail.com", "smtp_host": "relay.example", "smtp_port": "587",
                             "imap_port": 143, "default": "true", "login": "u"})
        self.assertEqual((r["smtp_host"], r["smtp_security"], r["imap_security"]),
                         ("relay.example", "starttls", "starttls"))
        self.assertTrue(r["default"])
        self.assertEqual(r["login"], "u")

    def test_validation(self):
        v = registry.validate
        self.assertEqual(v("email", {"address": "a@b.example", "imap_port": 993}), [])
        self.assertTrue(v("email", {"imap_port": 22}))
        self.assertTrue(v("email", {"smtp_port": 25}))
        self.assertTrue(v("email", {"address": "nope"}))
        self.assertTrue(v("email", {"imap_host": "bad host;rm"}))
        self.assertTrue(v("email", {"label": "x" * 41}))

    def test_extra_ports(self):
        import os
        os.environ["MAIL_EXTRA_SMTP_PORTS"] = "2525"
        try:
            self.assertEqual(registry.validate("email", {"smtp_port": 2525}), [])
        finally:
            del os.environ["MAIL_EXTRA_SMTP_PORTS"]

    def test_instance_keys(self):
        self.assertEqual(registry.instance_key("email", "lavoro"), "email:lavoro")
        self.assertEqual(registry.split_key("email:lavoro"), ("email", "lavoro"))
        self.assertEqual(registry.split_key("mealie"), ("mealie", ""))
        self.assertEqual(registry.split_key("mealie:x"), ("mealie:x", ""))   # not multi
        self.assertTrue(registry.instance_id_ok("lavoro-2"))
        for bad in ("", "Lavoro", "a b", "-x", "x" * 33, "a:b"):
            self.assertFalse(registry.instance_id_ok(bad), bad)

    def test_check_blocks_loopback(self):
        r = asyncio.run(Email().check({"address": "a@b.example", "password": "p",
                                       "imap_host": "localhost", "smtp_host": "localhost"}))
        self.assertEqual(r["imap"], "blocked")
        self.assertEqual(r["smtp"], "blocked")
        self.assertFalse(r["ok"])


if __name__ == "__main__":
    unittest.main()
