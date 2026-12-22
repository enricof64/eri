# SPDX-License-Identifier: MPL-2.0
"""The shared network-guard cases (shared/netguard-golden/cases.jsonl, SPEC R2), `download` kind.

`code_runner.netguard` is NOT an address guard: it decides which URLs a session may download without asking the owner
after it read private data (an allowlist of public artifact hosts). It never sees an IP, so it only takes the URL-shape
cases of that kind; the address cases belong to the profiles that connect (outbound, browser, mail, eri-pi, Rust)."""
import json
from pathlib import Path

import pytest

from code_runner import netguard

CASES = [json.loads(line) for line in
         (Path(__file__).resolve().parents[2] / "shared" / "netguard-golden" / "cases.jsonl").read_text().splitlines()]
USED = [c for c in CASES if c["expect"]["download"] != "n/a"]


def test_the_download_cases_are_there():
    assert len(USED) >= 20 and all(c["kind"] == "download" for c in USED)
    assert all(c["expect"]["download"] == "n/a" for c in CASES if c["kind"] != "download")


@pytest.mark.parametrize("c", USED, ids=lambda c: f"{c['id']}-{c['group']}")
def test_download_profile(c):
    got = "allow" if netguard.public_url(c["input"], c["hosts"]) else "block"
    assert got == c["expect"]["download"], c
