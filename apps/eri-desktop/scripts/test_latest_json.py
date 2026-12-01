# SPDX-License-Identifier: AGPL-3.0-only
import json
import os
import tempfile
import unittest

import latest_json as L

URL = "https://github.com/enricof64/eri/releases/download/desktop-v0.3.0/ERI.Chat_0.3.0_aarch64.app.tar.gz"


class Manifest(unittest.TestCase):
    def test_shape_is_what_the_updater_reads(self):
        m = L.manifest("0.3.0", "darwin-aarch64", URL, "c2ln\n", "n", "2026-11-29T00:00:00Z")
        self.assertEqual(m["version"], "0.3.0")
        self.assertEqual(m["platforms"], {"darwin-aarch64": {"signature": "c2ln", "url": URL}})

    def test_refuses_odd_input(self):
        for kw in ({"version": "v0.3"}, {"platform": "macos"}, {"url": "http://github.com/a/b/releases/download/t/x"},
                   {"url": "https://evil.example/a/b/releases/download/t/x"}, {"signature": "  "}):
            args = dict(version="0.3.0", platform="windows-x86_64", url=URL, signature="s")
            args.update(kw)
            with self.assertRaises(ValueError):
                L.manifest(**args)

    def test_cli_writes_a_file(self):
        with tempfile.TemporaryDirectory() as d:
            sig = os.path.join(d, "x.sig")
            open(sig, "w").write("SIGDATA\n")
            out = os.path.join(d, "o.json")
            self.assertEqual(L.main(["--version", "1.2.3", "--platform", "windows-x86_64", "--url", URL, "--sig-file", sig, "--out", out]), 0)
            self.assertEqual(json.load(open(out))["platforms"]["windows-x86_64"]["signature"], "SIGDATA")


if __name__ == "__main__":
    unittest.main()
