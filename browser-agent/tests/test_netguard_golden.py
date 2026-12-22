# SPDX-License-Identifier: MPL-2.0
"""The shared network-guard cases (shared/netguard-golden/cases.jsonl, SPEC R2) through the `browser` profile
(`browser_agent.netpolicy`): address, port and DNS cases. The same file runs against the other copies of the guard
and the Rust crate `eri-netguard`; only verdicts are compared. See shared/netguard-golden/README.md."""
import ipaddress
import json
from pathlib import Path

import pytest

from browser_agent import netpolicy
from browser_agent.netpolicy import Blocked

CASES = [json.loads(line) for line in
         (Path(__file__).resolve().parents[2] / "shared" / "netguard-golden" / "cases.jsonl").read_text().splitlines()]
USED = [c for c in CASES if c["expect"]["browser"] != "n/a"]
ENV = ("BROWSER_ALLOWED_NETWORKS", "BROWSER_ALLOWED_HOSTS", "BROWSER_ALLOWED_PORTS", "BROWSER_ALLOWED_PRIVATE_PORTS")


def _resolver(dns):
    def resolver(host, port):
        if host in dns:
            return list(dns[host])
        try:                                    # getaddrinfo hands an IP literal back as it is
            ipaddress.ip_address(host)
            return [host]
        except ValueError:
            raise OSError("no such host")
    return resolver


@pytest.mark.parametrize("c", USED, ids=lambda c: f"{c['id']}-{c['group']}")
def test_browser_profile(c, monkeypatch):
    for k in ENV:
        monkeypatch.delenv(k, raising=False)
    env = c.get("env") or {}
    for key, name in (("networks", "BROWSER_ALLOWED_NETWORKS"), ("hosts", "BROWSER_ALLOWED_HOSTS"),
                      ("ports", "BROWSER_ALLOWED_PORTS"), ("private_ports", "BROWSER_ALLOWED_PRIVATE_PORTS")):
        if env.get(key):
            monkeypatch.setenv(name, ",".join(str(x) for x in env[key]))
    monkeypatch.setattr(netpolicy, "RESOLVER", _resolver(c.get("dns") or {}))
    try:
        if c["kind"] == "ip":
            netpolicy.check_ip(c["input"], c.get("host", "h.example.com"), c.get("port", 443))
        else:
            assert c["kind"] == "resolve"
            netpolicy.resolve(c["host"], c["port"])
        got = "allow"
    except Blocked:
        got = "block"
    assert got == c["expect"]["browser"], c
