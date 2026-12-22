# SPDX-License-Identifier: MPL-2.0
"""The shared network-guard cases (shared/netguard-golden/cases.jsonl, SPEC R2) through the import path brain-assist
uses, `assist.mcp_client.netguard`. That module IS `brain_core.netguard` (same object, `sys.modules` alias), so the
test also pins that: a second, drifting copy would be caught here. Only verdicts are compared."""
import ipaddress
import json
from pathlib import Path

import pytest

from assist.mcp_client import netguard
from brain_core import netguard as shared

CASES = [json.loads(line) for line in
         (Path(__file__).resolve().parents[2] / "shared" / "netguard-golden" / "cases.jsonl").read_text().splitlines()]
USED = [c for c in CASES if c["expect"]["outbound"] != "n/a"]
ENV = ("OUTBOUND_ALLOWED_NETWORKS", "OUTBOUND_ALLOWED_HOSTS", "MCP_ALLOWED_NETWORKS", "MCP_ALLOWED_HOSTS",
       "OUTBOUND_GUARD_MODE")


def test_the_brain_assist_import_path_is_the_shared_module():
    assert netguard is shared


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


def _host_url(host, port):
    h = host if (host.startswith("[") or ":" not in host) else f"[{host}]"
    return f"https://{h}:{port}/"


@pytest.mark.parametrize("c", USED, ids=lambda c: f"{c['id']}-{c['group']}")
def test_outbound_profile_via_brain_assist(c, monkeypatch):
    for k in ENV:
        monkeypatch.delenv(k, raising=False)
    env = c.get("env") or {}
    if env.get("networks"):
        monkeypatch.setenv("OUTBOUND_ALLOWED_NETWORKS", ",".join(env["networks"]))
    if env.get("hosts"):
        monkeypatch.setenv("OUTBOUND_ALLOWED_HOSTS", ",".join(env["hosts"]))
    monkeypatch.setattr(netguard, "RESOLVER", _resolver(c.get("dns") or {}))
    k = c["kind"]
    try:
        if k == "ip":
            netguard.check_ip(c["input"], c.get("host", "h.example.com"), c.get("allowlist", True))
        elif k == "resolve":
            netguard.vet_sync(_host_url(c["host"], c["port"]))
        elif k == "url":
            netguard.vet_sync(c["input"])
        else:
            assert k == "redirect"
            base = netguard.vet_sync(c["base"])
            assert netguard.same_origin(base, c["location"]) is (c["expect"]["outbound"] == "allow"), c
            return
        got = "allow"
    except netguard.BlockedURL:
        got = "block"
    assert got == c["expect"]["outbound"], c
