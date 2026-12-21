# SPDX-License-Identifier: MPL-2.0
"""The shared network-guard cases (shared/netguard-golden/cases.jsonl, SPEC R2), run through the `outbound` profile
(brain_core.netguard) and the `mail` profile (brain_core.mail_check). The same file is run by the other copies of the
guard (browser-agent, eri-pi, code-runner, brain-assist) and by the Rust crate `eri-netguard`: a rule that changes in
one of them changes here too, or this test fails. Only verdicts are compared; where the profiles differ the case is
marked `diverge` and README.md in that folder says why."""
import ipaddress
import json
import os
from pathlib import Path

import pytest

from brain_core import mail_check, netguard

CASES = [json.loads(line) for line in
         (Path(__file__).resolve().parents[2] / "shared" / "netguard-golden" / "cases.jsonl").read_text().splitlines()]
H = "h.example.com"
ENV = ("OUTBOUND_ALLOWED_NETWORKS", "OUTBOUND_ALLOWED_HOSTS", "MCP_ALLOWED_NETWORKS", "MCP_ALLOWED_HOSTS",
       "MAIL_ALLOW_PRIVATE_CIDRS", "OUTBOUND_GUARD_MODE")


def _use(profile):
    return [c for c in CASES if c["expect"].get(profile, "n/a") != "n/a"]


def _env(monkeypatch, env):
    for k in ENV:
        monkeypatch.delenv(k, raising=False)
    env = env or {}
    if env.get("networks"):
        monkeypatch.setenv("OUTBOUND_ALLOWED_NETWORKS", ",".join(env["networks"]))
        monkeypatch.setenv("MAIL_ALLOW_PRIVATE_CIDRS", ",".join(env["networks"]))
    if env.get("hosts"):
        monkeypatch.setenv("OUTBOUND_ALLOWED_HOSTS", ",".join(env["hosts"]))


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


def _verdict(fn):
    try:
        fn()
        return "allow"
    except netguard.BlockedURL:
        return "block"
    except mail_check._Code:
        return "block"


@pytest.mark.parametrize("c", _use("outbound"), ids=lambda c: f"{c['id']}-{c['group']}")
def test_outbound_profile(c, monkeypatch):
    _env(monkeypatch, c.get("env"))
    monkeypatch.setattr(netguard, "RESOLVER", _resolver(c.get("dns") or {}))
    k = c["kind"]
    if k == "ip":
        got = _verdict(lambda: netguard.check_ip(c["input"], c.get("host", H), c.get("allowlist", True)))
    elif k == "resolve":
        got = _verdict(lambda: netguard.vet_sync(_host_url(c["host"], c["port"])))
    elif k == "url":
        got = _verdict(lambda: netguard.vet_sync(c["input"]))
    else:
        assert k == "redirect"
        try:
            base = netguard.vet_sync(c["base"])
            got = "allow" if netguard.same_origin(base, c["location"]) else "block"
        except netguard.BlockedURL:
            got = "block"
    assert got == c["expect"]["outbound"], c


@pytest.mark.parametrize("c", _use("mail"), ids=lambda c: f"{c['id']}-{c['group']}")
def test_mail_profile(c, monkeypatch):
    _env(monkeypatch, c.get("env"))
    if c["kind"] == "ip":
        resolver = lambda h, p: [c["input"]]            # noqa: E731
        host, port = c.get("host", H), c.get("port", 443)
    else:
        assert c["kind"] == "resolve"
        resolver, host, port = _resolver(c.get("dns") or {}), c["host"], c["port"]
    got = _verdict(lambda: mail_check.pin(host, port, resolver, mail_check.default_policy))
    assert got == c["expect"]["mail"], c


def test_the_file_covers_what_it_promises():
    kinds = {c["kind"] for c in CASES}
    assert {"ip", "resolve", "url", "redirect", "download"} <= kinds
    groups = {c["group"] for c in CASES}
    for g in ("v4-cloud-metadata", "v6-mapped", "v6-nat64", "dns-rebinding", "url-userinfo", "url-numeric", "redirect-origin",
              "url-scheme", "url-port", "dns-trailing-dot", "port-private-allowlisted-net"):
        assert g in groups, g
    assert [c["id"] for c in CASES] == list(range(len(CASES)))
    for c in CASES:
        assert set(c["expect"]) == {"outbound", "browser", "mail", "eripi", "download"}
        assert all(v in ("allow", "block", "n/a") for v in c["expect"].values())
        live = {v for p, v in c["expect"].items() if v != "n/a" and p != "download"}
        assert ("diverge" in c) == (len(live) > 1), c
