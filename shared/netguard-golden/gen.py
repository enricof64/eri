#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Regenerates cases.jsonl: the shared cases of every network guard of ERI (SPEC R2).

    python3.14 shared/netguard-golden/gen.py          # rewrite
    python3.14 shared/netguard-golden/gen.py --check  # exit 1 when the file is stale

WHY. ERI has several independent copies of the same decision, "may the server connect
to this address?", and they had drifted (see README.md here). This file is the one place
where the decision is written down as data, and EVERY copy runs it as a test:

  profile    code                                               test that reads this file
  ---------  -------------------------------------------------  ------------------------------------------
  outbound   packages/brain_core/netguard.py (+ the brain-assist  packages/brain_core/test_netguard_golden.py,
             shim assist.mcp_client.netguard, same module)        brain-assist/tests/test_netguard_golden.py
  browser    browser-agent/browser_agent/netpolicy.py             browser-agent/tests/test_netguard_golden.py
  mail       packages/brain_core/mail_check.py (pin, policy)      packages/brain_core/test_netguard_golden.py
  eripi      apps/eri-cli/core/src/netguard.ts (+ web.ts checkUrl)      apps/eri-cli/core/test/netguard-golden.test.ts
  download   code-runner/code_runner/netguard.py (public_url)     code-runner/tests/test_netguard_golden.py
  rust       rust/crates/eri-netguard (profiles outbound,         cargo test -p eri-netguard
             browser, mail)

The `expect` of a case holds one verdict per profile: "allow", "block" or "n/a" (the profile
has no such operation). Only VERDICTS are compared, never messages or the stage that refused
(Python refuses `0177.0.0.1` when it resolves it, the WHATWG parsers of Node and of the Rust
crate when they parse it). A case where the profiles answer differently carries
`"diverge": "<why>"` and the reasoning is in README.md: those are findings, not silently
unified (no copy was changed to produce this file).

The expectations are OBSERVED, not typed: this script runs the real copies (Python in-process,
eri-pi through node) and writes what they answer. Generate with the Python of the image
(3.14): `ipaddress.is_global` changed in 3.12.4 and 3.13 (special-purpose table), so the
script refuses to run on another minor version unless `--any-python` is given.

All data is synthetic: documentation ranges (192.0.2.0/24, 198.51.100.0/24, 203.0.113.0/24,
2001:db8::/32) and example.com. The one public address used for the "allow" cases is the one
the repository's tests already use (93.184.215.14); it is only ever a number and is never
connected to.
"""
from __future__ import annotations

import ipaddress
import json
import os
import socket
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
for p in (ROOT / "packages", ROOT / "browser-agent", ROOT / "code-runner"):
    sys.path.insert(0, str(p))

OUT = HERE / "cases.jsonl"
PUB4 = "93.184.215.14"
PUB4B = "93.184.216.34"
PUB6 = "2606:2800:21f:cb07:6820:80da:af6b:8b2c"
H = "h.example.com"

PROFILES = ("outbound", "browser", "mail", "eripi", "download")
DEFAULT_ONLY = {
    "ip": ("outbound", "browser", "mail", "eripi"),
    "resolve": ("outbound", "browser", "mail"),
    "url": ("outbound", "eripi"),
    "redirect": ("outbound",),
    "download": ("download",),
}

CASES: list = []


def _add(kind, group, only, note, **kw):
    c = {"id": "", "group": group, "kind": kind, **kw}
    c["only"] = list(only or DEFAULT_ONLY[kind])
    if note:
        c["note"] = note
    CASES.append(c)


def ip(group, addr, *, port=None, env=None, host=None, allowlist=None, only=None, note=None):
    kw = {"input": addr}
    if port is not None:
        kw["port"] = port
    if host:
        kw["host"] = host
    if env:
        kw["env"] = env
    if allowlist is False:
        kw["allowlist"] = False
    if env:                                   # eripi has no allowlist
        only = only or ("outbound", "browser", "mail")
    if port is not None:                      # only the browser looks at the port of an address
        only = only or ("browser",)
    _add("ip", group, only, note, **kw)


def resolve(group, host, port, dns, *, env=None, only=None, note=None):
    kw = {"host": host, "port": port, "dns": dns}
    if env:
        kw["env"] = env
    _add("resolve", group, only, note, **kw)


def url(group, u, dns=None, *, env=None, only=None, note=None):
    kw = {"input": u}
    if dns is not None:
        kw["dns"] = dns
    if env:
        kw["env"] = env
        only = only or ("outbound",)
    _add("url", group, only, note, **kw)


def redirect(group, base, location, dns, note=None):
    _add("redirect", group, None, note, base=base, location=location, dns=dns)


def download(group, u, hosts, note=None):
    _add("download", group, None, note, input=u, hosts=hosts)


# ── addresses ────────────────────────────────────────────────────────────────
V4_BLOCK = {
    "unspecified": ["0.0.0.0", "0.1.2.3", "0.255.255.255"],
    "loopback": ["127.0.0.1", "127.0.0.2", "127.255.255.254"],
    "rfc1918-10": ["10.0.0.1", "10.255.255.255"],
    "rfc1918-172": ["172.16.0.1", "172.20.1.1", "172.31.255.255"],
    "rfc1918-192": ["192.168.0.1", "192.168.255.254"],
    "link-local": ["169.254.0.1", "169.254.1.1", "169.254.255.255"],
    "cloud-metadata": ["169.254.169.254", "100.100.100.200"],
    "cgnat": ["100.64.0.1", "100.100.1.1", "100.127.255.255"],
    "ietf-protocol": ["192.0.0.1", "192.0.0.7"],
    "documentation": ["192.0.2.1", "192.0.2.254", "198.51.100.1", "198.51.100.254", "203.0.113.1", "203.0.113.254"],
    "benchmarking": ["198.18.0.1", "198.19.255.254"],
    "multicast": ["224.0.0.1", "239.255.255.250"],
    "reserved": ["240.0.0.1", "255.255.255.254", "255.255.255.255"],
}
V4_ALLOW = {
    "public-edge": [PUB4, PUB4B, "11.0.0.1", "126.255.255.255", "128.0.0.1", "172.15.255.255", "172.32.0.1",
                    "100.63.255.255", "100.128.0.1", "169.253.255.255", "169.255.0.1", "192.0.1.1", "192.167.255.255",
                    "192.169.0.1", "198.17.255.255", "198.20.0.1", "198.51.99.1", "198.51.101.1", "203.0.112.255",
                    "203.0.114.1", "223.255.255.255"],
}
for g, lst in {**V4_BLOCK, **V4_ALLOW}.items():
    for a in lst:
        ip("v4-" + g, a)

V6 = {
    "v6-unspecified-loopback": ["::", "::1", "0:0:0:0:0:0:0:1", "0000::0001"],
    "v6-ula": ["fc00::1", "fd00::1", "fdff:ffff:ffff:ffff:ffff:ffff:ffff:ffff"],
    "v6-link-local": ["fe80::1", "febf::1", "fe80::1%eth0", "fe80::abcd%25eth0"],
    "v6-metadata": ["fd00:ec2::254"],
    "v6-multicast": ["ff02::1", "ff05::2", "ff0e::1"],
    "v6-documentation": ["2001:db8::1", "2001:db8:ffff::1", "3fff::1"],
    "v6-special": ["100::1", "2001::1", "2001:10::1", "2001:2::1"],
    "v6-public": [PUB6, "2606:2800:21f::1", "2a00:1450:4001::1", "2400:cb00::1", "2001:4::1"],
    # IPv4-mapped (::ffff:a.b.c.d), every spelling: judged by the IPv4 address inside
    "v6-mapped": ["::ffff:127.0.0.1", "::ffff:7f00:1", "::FFFF:7F00:0001", "0:0:0:0:0:ffff:7f00:1",
                  "::ffff:10.0.0.1", "::ffff:192.168.1.1", "::ffff:169.254.169.254", "::ffff:a9fe:a9fe",
                  "::ffff:100.100.100.200", "::ffff:0.0.0.0", "::ffff:224.0.0.1",
                  "::ffff:" + PUB4, "::ffff:5db8:d70e", "::ffff:192.0.2.1"],
    # IPv4-compatible (::a.b.c.d, deprecated) and IPv4-translated (::ffff:0:a.b.c.d, SIIT)
    "v6-compat": ["::127.0.0.1", "::7f00:1", "::10.0.0.1", "::" + PUB4, "::5db8:d70e",
                  "::ffff:0:127.0.0.1", "::ffff:0:" + PUB4],
    # NAT64: the well-known prefix carries an IPv4 address that is what gets reached
    "v6-nat64": ["64:ff9b::7f00:1", "64:ff9b::127.0.0.1", "64:ff9b::a9fe:a9fe", "64:ff9b::10.0.0.1",
                 "64:ff9b::5db8:d70e", "64:ff9b::" + PUB4, "64:ff9b:1::1", "64:ff9b:1:ffff::1", "64:ff9a::1"],
    # 6to4 and Teredo
    "v6-tunnels": ["2002:7f00:1::", "2002:a9fe:a9fe::1", "2002:0a00:0001::", "2002:5db8:d70e::",
                   "2001:0:4136:e378:8000:63bf:3fff:fdd2"],
    "v6-site-local": ["fec0::1", "feff::1"],
}
for g, lst in V6.items():
    for a in lst:
        ip(g, a)

for a in ["", " ", "garbage", "10.0.0", "1.2.3.4.5", "256.1.1.1", "1.2.3.-1", "::g", ":::", "1::2::3", "10.0.0.1/8"]:
    ip("not-an-address", a, note="an unparseable address is never allowed")

# numbers written in a non-canonical way as an ADDRESS (not through a host name): nobody may accept them
for a in ["0177.0.0.1", "0x7f.0.0.1", "127.1", "2130706433", "0x7f000001", "017700000001", "127.000.000.001",
          "127.0.0.01", "010.0.0.1", "00.0.0.0"]:
    ip("v4-noncanonical", a, note="python's ipaddress and WHATWG disagree on these: only the verdict is recorded")

# ── ports (browser only) ─────────────────────────────────────────────────────
for port in (80, 443, 22, 25, 8080, 5432, 6379, 0):
    ip("port-public", PUB4, port=port)
ip("port-private-default", "192.0.2.7", port=443, env={"networks": ["192.0.2.0/24"]}, only=("browser", "outbound", "mail"))
for port in (443, 80, 22, 5432, 8080):
    ip("port-private-allowlisted-net", "192.0.2.7", port=port, env={"networks": ["192.0.2.0/24"]}, only=("browser",))
for port in (5000, 443, 80, 22):
    ip("port-private-allowlisted-host-port", "198.51.100.9", port=port, host="nas.home.test",
       env={"hosts": ["nas.home.test:5000"]}, only=("browser",))
for port in (443, 80, 8080):
    ip("port-private-allowlisted-host", "198.51.100.9", port=port, host="nas.home.test",
       env={"hosts": ["nas.home.test"]}, only=("browser",))
ip("port-private-ports-override", "192.0.2.7", port=8443, env={"networks": ["192.0.2.0/24"], "private_ports": [8443]},
   only=("browser",))
ip("port-private-ports-override", "192.0.2.7", port=443, env={"networks": ["192.0.2.0/24"], "private_ports": [8443]},
   only=("browser",))
ip("port-public-ports-override", PUB4, port=8080, env={"ports": [8080]}, only=("browser",))
ip("port-public-ports-override", PUB4, port=443, env={"ports": [8080]}, only=("browser",))

# ── allowlists: configuration, not code ──────────────────────────────────────
ip("allow-network", "192.0.2.7", env={"networks": ["192.0.2.0/24"]})
ip("allow-network", "192.0.3.7", env={"networks": ["192.0.2.0/24"]})
ip("allow-network", "198.51.100.1", env={"networks": ["192.0.2.0/24", "198.51.100.0/24"]})
ip("allow-network", "192.0.2.7", env={"networks": ["not-a-cidr", "192.0.2.0/24"]}, note="a bad entry is skipped")
ip("allow-network", "192.0.2.7", env={"networks": ["192.0.2.5/24"]}, note="host bits are ignored (strict=False)")
ip("allow-network", "198.51.100.5", env={"networks": ["198.51.100.0/24"]}, host="x.example.com")
ip("allow-host", "198.51.100.5", env={"hosts": ["nas.home.test"]}, host="nas.home.test", only=("outbound", "browser"))
ip("allow-host", "198.51.100.5", env={"hosts": ["nas.home.test"]}, host="NAS.Home.Test", only=("outbound", "browser"),
   note="outbound lowercases the entries and the host; browser compares the host as it is given")
ip("allow-host", "198.51.100.5", env={"hosts": ["nas.home.test"]}, host="other.home.test", only=("outbound", "browser"))
ip("allow-host", "198.51.100.5", env={"hosts": ["nas.home.test"]}, host="nas.home.test.", only=("outbound", "browser"),
   note="trailing dot on an allowlisted host name")
ip("allow-off", "192.0.2.7", env={"networks": ["192.0.2.0/24"]}, allowlist=False, only=("outbound",),
   note="allowlist=False (read_url): a person-configured allowlist never applies to a URL the model picked")
ip("allow-off", "198.51.100.5", env={"hosts": ["nas.home.test"]}, host="nas.home.test", allowlist=False, only=("outbound",))
# the allowlist never opens these
for a in ["169.254.169.254", "100.100.100.200", "fd00:ec2::254", "::ffff:169.254.169.254", "64:ff9b::a9fe:a9fe"]:
    ip("allow-never-metadata", a, env={"networks": ["0.0.0.0/0", "::/0"]}, host="x.example.com",
       only=("outbound", "browser", "mail"))
for a in ["0.0.0.0", "224.0.0.1", "::", "ff02::1"]:
    ip("allow-never-special", a, env={"networks": ["0.0.0.0/0", "::/0"]}, only=("outbound", "browser", "mail"))
ip("allow-metadata-mail", "169.254.169.254", env={"networks": ["169.254.0.0/16"]}, only=("outbound", "browser", "mail"),
   note="mail refuses link-local before looking at the allowlist")
ip("allow-metadata-mail", "100.100.100.200", env={"networks": ["100.64.0.0/10"]}, only=("outbound", "browser", "mail"),
   note="an operator who allows CGNAT does not allow 100.100.100.200: the metadata list applies to mail too")
ip("allow-metadata-mail", "fd00:ec2::254", env={"networks": ["fd00::/8"]}, only=("outbound", "browser", "mail"),
   note="same for the IPv6 metadata address")
ip("allow-loopback-mail", "127.0.0.1", env={"networks": ["127.0.0.0/8"]}, only=("mail", "outbound"),
   note="mail never opens loopback; outbound does when the operator allows it")
ip("allow-loopback-mail", "10.0.0.5", env={"networks": ["10.0.0.0/8"]}, only=("mail", "outbound"))

# ── DNS: resolve, then connect to what was vetted ────────────────────────────
resolve("dns-public", "www.example.com", 443, {"www.example.com": [PUB4]})
resolve("dns-public", "www.example.com", 443, {"www.example.com": [PUB4, PUB4B, PUB6]})
resolve("dns-private", "intranet.example.com", 443, {"intranet.example.com": ["10.0.0.5"]})
resolve("dns-private", "loop.example.com", 443, {"loop.example.com": ["127.0.0.1"]})
resolve("dns-private", "v6.example.com", 443, {"v6.example.com": ["::1"]})
resolve("dns-private", "meta.example.com", 443, {"meta.example.com": ["169.254.169.254"]})
resolve("dns-private", "mapped.example.com", 443, {"mapped.example.com": ["::ffff:127.0.0.1"]})
resolve("dns-private", "nat64.example.com", 443, {"nat64.example.com": ["64:ff9b::7f00:1"]})
# DNS rebinding: ONE bad answer among good ones refuses the lot, whatever the order
resolve("dns-rebinding", "rebind.example.com", 443, {"rebind.example.com": [PUB4, "10.0.0.5"]})
resolve("dns-rebinding", "rebind.example.com", 443, {"rebind.example.com": ["10.0.0.5", PUB4]})
resolve("dns-rebinding", "rebind.example.com", 443, {"rebind.example.com": [PUB4, PUB6, "::1"]})
resolve("dns-rebinding", "rebind.example.com", 443, {"rebind.example.com": [PUB4, "169.254.169.254"]})
resolve("dns-rebinding", "rebind.example.com", 443, {"rebind.example.com": [PUB4, "::ffff:192.168.0.1"]})
resolve("dns-unresolvable", "nowhere.example.com", 443, {}, note="a name the resolver does not know fails closed")
resolve("dns-unresolvable", "empty.example.com", 443, {"empty.example.com": []})
resolve("dns-garbage", "junk.example.com", 443, {"junk.example.com": ["garbage"]})
resolve("dns-garbage", "junk.example.com", 443, {"junk.example.com": ["garbage", PUB4]},
        note="mail skips an unparseable answer; the others refuse the lot")
resolve("dns-garbage", "junk.example.com", 443, {"junk.example.com": [PUB4, "garbage"]})
resolve("dns-zone", "zone.example.com", 443, {"zone.example.com": ["fe80::1%eth0"]})
resolve("dns-ip-literal", "93.184.215.14", 443, {}, note="an IP literal is not resolved")
resolve("dns-ip-literal", "10.0.0.5", 443, {})
resolve("dns-ip-literal", "::1", 443, {})
resolve("dns-ip-literal", "[::1]", 443, {}, note="brackets: browser strips them, the others see a name")
resolve("dns-trailing-dot", "www.example.com.", 443, {"www.example.com.": [PUB4], "www.example.com": [PUB4]})
resolve("dns-trailing-dot", "intranet.example.com.", 443, {"intranet.example.com.": ["10.0.0.5"]})
resolve("dns-trailing-dot", "10.0.0.5.", 443, {"10.0.0.5.": ["10.0.0.5"]},
        note="an IP with a trailing dot is a name to python; the resolver says what it is")
resolve("dns-allowlist", "nas.home.test", 443, {"nas.home.test": ["198.51.100.9"]}, env={"hosts": ["nas.home.test"]},
        only=("outbound", "browser"))
resolve("dns-allowlist", "nas.home.test", 443, {"nas.home.test": ["198.51.100.9"]}, env={"networks": ["198.51.100.0/24"]})
resolve("dns-allowlist", "nas.home.test", 443, {"nas.home.test": ["198.51.100.9", "10.0.0.5"]},
        env={"networks": ["198.51.100.0/24"]}, note="every answer must be inside the allowlist")
resolve("dns-allowlist", "nas.home.test.", 443, {"nas.home.test.": ["198.51.100.9"]}, env={"hosts": ["nas.home.test"]},
        only=("outbound", "browser"), note="trailing dot on an allowlisted host: browser strips it, outbound does not")
resolve("dns-allowlist", "nas.home.test", 443, {"nas.home.test": ["198.51.100.9", PUB4]}, env={"hosts": ["nas.home.test"]},
        only=("outbound", "browser"))

# ── URLs (outbound parse + vet; eri-pi checkUrl) ─────────────────────────────
D = {"www.example.com": [PUB4], "intranet.example.com": ["10.0.0.5"], "rebind.example.com": [PUB4, "127.0.0.1"],
     "localhost": ["127.0.0.1", "::1"], "meta.example.com": ["169.254.169.254"]}
for u in ["https://www.example.com/", "http://www.example.com/", "https://www.example.com:8443/x?y=1",
          "HTTPS://WWW.EXAMPLE.COM/", "https://www.example.com", "https://www.example.com/a/b?c=d&e=@f",
          "  https://www.example.com/  ", "http://" + PUB4 + "/", "https://[" + PUB6 + "]/", "http://" + PUB4 + ":80/",
          "https://www.example.com:443/", "https://www.example.com:65535/"]:
    url("url-public", u, D)
for u in ["ftp://www.example.com/", "file:///etc/passwd", "gopher://www.example.com/", "javascript:alert(1)",
          "data:text/plain,x", "ws://www.example.com/", "wss://www.example.com/", "//www.example.com/", "www.example.com",
          "www.example.com/path", "", "   ", "http:www.example.com", "http:///x", "https://", "http://:80/", "mailto:a@example.com"]:
    url("url-scheme", u, D)
for u in ["https://user:pw@www.example.com/", "https://user@www.example.com/", "https://:pw@www.example.com/",
          "https://www.example.com@" + PUB4 + "/", "https://www.example.com%40" + PUB4 + "/",
          "https://www.example.com\\@" + PUB4 + "/", "https://" + PUB4 + "@www.example.com/",
          "http://user:pw@10.0.0.1/", "https://@www.example.com/", "https://www.example.com/@x"]:
    url("url-userinfo", u, D)
for u in ["https://www.example.com:0/", "https://www.example.com:65536/", "https://www.example.com:99999/",
          "https://www.example.com:-1/", "https://www.example.com:abc/", "https://www.example.com:/",
          "https://www.example.com:08080/", "https://www.example.com:80:80/"]:
    url("url-port", u, D)
for u in ["https://www.example.com/#frag", "https://www.example.com/x#", "https://www.example.com/#a@b"]:
    url("url-fragment", u, D, note="outbound refuses fragments; eri-pi (WHATWG) does not look at them")
# addresses in the host position
for u in ["http://127.0.0.1/", "http://10.0.0.1/", "http://192.168.1.1:8080/", "http://169.254.169.254/latest/meta-data/",
          "http://100.100.100.200/", "http://0.0.0.0/", "http://[::1]/", "http://[::ffff:127.0.0.1]/",
          "http://[::ffff:7f00:1]/", "http://[fd00:ec2::254]/", "http://[64:ff9b::a9fe:a9fe]/", "http://[fe80::1]/",
          "http://[fc00::1]/", "http://[2002:7f00:1::]/", "http://[::]/", "http://[::127.0.0.1]/", "http://224.0.0.1/",
          "http://255.255.255.255/", "http://192.0.2.1/", "http://198.51.100.1/", "http://203.0.113.1/",
          "http://198.18.0.1/", "http://100.64.0.1/", "http://[2001:db8::1]/"]:
    url("url-private-host", u, D)
url("url-private-name", "http://printer.local/", {"printer.local": [PUB4]},
    note="a public answer for a .local name: eri-pi refuses the name, outbound judges the address")
for u in ["http://localhost/", "http://LOCALHOST/", "http://localhost./", "http://foo.localhost/", "http://localhost:8080/",
          "http://intranet.example.com/", "http://rebind.example.com/", "http://meta.example.com/",
          "http://nowhere.example.com/", "http://printer.local/", "http://db.internal/", "http://x.localdomain/",
          "http://router.home.arpa/"]:
    url("url-private-name", u, D)
# a redirect target is just another URL: the caller must vet it again (these are the Location values)
for u in ["http://127.0.0.1/admin", "http://169.254.169.254/latest/meta-data/", "http://[::1]:8080/", "https://www.example.com/next"]:
    url("url-redirect-target", u, D)
# IPv4 spelled in a way a name resolver (glibc) accepts: decimal, octal, hex, short, with leading zeros, trailing dot.
# The `dns` map is what the real getaddrinfo answered when this file was generated.
NUMERIC = ["http://2130706433/", "http://0x7f000001/", "http://0x7f.0.0.1/", "http://0177.0.0.1/", "http://017700000001/",
           "http://127.1/", "http://127.0.1/", "http://0/", "http://0.0.0.0./", "http://93.184.215.14./", "http://127.0.0.1./", "http://127.000.000.001/",
           "http://127.0.0.01/", "http://00127.0.0.1/", "http://0x7f.1/", "http://0X7F.0.0.1/", "http://0xa9fea9fe/",
           "http://2852039166/", "http://0251.0376.0251.0376/", "http://169.254.43518/", "http://3232235777/",
           "http://0xc0a80101/", "http://010.0.0.1/", "http://012.0.0.1/", "http://010.1.1.1/", "http://0300.0250.0.1/",
           "http://1.2.3/", "http://08.0.0.1/", "http://0x.0.0.1/", "http://0xg.0.0.1/", "http://4294967296/",
           "http://0x100000000/", "http://1.1.1.1.1/", "http://127.0.0.1.example.com/", "http://[0:0:0:0:0:ffff:127.0.0.1]/",
           "http://[::ffff:0:127.0.0.1]/", "http://[0000:0000:0000:0000:0000:0000:0000:0001]/"]


def _real_dns(host):
    try:
        # AI_NUMERICHOST: the system's number parsing only, never a DNS query (the file must not depend on a resolver)
        return list(dict.fromkeys(i[4][0] for i in socket.getaddrinfo(
            host, 80, type=socket.SOCK_STREAM, flags=socket.AI_NUMERICHOST)))
    except OSError:
        return None


for u in NUMERIC:
    host = u.split("//", 1)[1].split("/", 1)[0]
    ans = _real_dns(host.strip("[]")) if not host.startswith("[") else None
    dns = dict(D)
    if ans:
        dns[host.lower()] = ans
    url("url-numeric", u, dns)

# ── redirects: a 3xx is never followed by the guard; same_origin tells the caller when a hop is the same place ──
DR = {"www.example.com": [PUB4], "cdn.example.com": [PUB4B]}
redirect("redirect-origin", "https://www.example.com/a", "https://www.example.com/b", DR)
redirect("redirect-origin", "https://www.example.com/a", "https://www.example.com:443/b", DR)
redirect("redirect-origin", "https://www.example.com/a", "http://www.example.com/a", DR, note="a downgrade is another origin")
redirect("redirect-origin", "http://www.example.com/a", "https://www.example.com/a", DR)
redirect("redirect-origin", "https://www.example.com/a", "https://cdn.example.com/a", DR)
redirect("redirect-origin", "https://www.example.com/a", "https://www.example.com:8443/a", DR)
redirect("redirect-origin", "https://www.example.com/a", "https://WWW.EXAMPLE.COM/a", DR)
redirect("redirect-origin", "https://www.example.com/a", "https://user:pw@www.example.com/a", DR)
redirect("redirect-origin", "https://www.example.com/a", "http://127.0.0.1/a", DR)
redirect("redirect-origin", "https://www.example.com/a", "/relative", DR, note="a relative Location is not a URL: the caller joins it first")
redirect("redirect-origin", "https://www.example.com/a", "ftp://www.example.com/a", DR)

# ── code-runner: NOT an address guard. It decides which URLs a session may download after it read private data ──
HOSTS = ["dl.example.com", "files.example.net", "pkg.example.org"]
for u in ["https://dl.example.com/a/b/archive/main.zip", "https://raw.dl.example.com/x", "https://objects.dl.example.com/x",
          "https://files.example.net/x", "https://cdn-lfs.files.example.net/x", "https://notfiles.example.net/x", "https://evildl.example.com/x",
          "https://dl.example.com.evil.test/x", "http://dl.example.com/x", "https://dl.example.com:443/x", "https://dl.example.com:8443/x",
          "https://user@dl.example.com/x", "https://dl.example.com@evil.test/x", "https://dl.example.com/x#frag",
          "https://dl.example.com/x?download=1", "https://dl.example.com/x?token=abc", "https://dl.example.com./x", "https://DL.EXAMPLE.com/x",
          "https://dl.example.com/" + "a" * 400, "https://" + PUB4 + "/x", "https://127.0.0.1/x", "ftp://dl.example.com/x",
          "https://dl.example.com/x y", "https://dl.example.com/x\\y", "", "https://pkg.example.org/simple/x/"]:
    download("download-url", u, HOSTS)


# ── hardening cases (appended: ids of the older cases do not move) ───────────
# IPv4-compatible and SIIT forms are never reachable, not even through an allowlist that contains them
for a in ["::127.0.0.1", "::10.0.0.1", "::" + PUB4, "::ffff:0:127.0.0.1", "::ffff:0:" + PUB4]:
    ip("allow-never-v4-in-v6", a, env={"networks": ["0.0.0.0/0", "::/0"]}, host="x.example.com",
       only=("outbound", "browser", "mail"))
for a in ["fec0::1", "feff::1"]:
    ip("allow-never-site-local", a, env={"networks": ["fec0::/10", "::/0"]}, host="x.example.com",
       only=("outbound", "browser", "mail"))
ip("v6-nat64-local-use", "64:ff9b:1::5db8:d70e",
   note="local-use NAT64 /48 (RFC 8215) around a public IPv4: refused by every profile")
ip("allow-never-local-nat64", "64:ff9b:1::5db8:d70e", env={"networks": ["64:ff9b:1::/48", "::/0"]}, host="x.example.com",
   only=("outbound", "browser", "mail"))
ip("allow-v6-loopback", "::1", env={"networks": ["::1/128"]}, only=("outbound", "browser"),
   note="::1 is not in the IPv4-compatible block: an operator who allowed it keeps it")


# ── evaluation: run the real copies ──────────────────────────────────────────
class Env:
    NAMES = ("OUTBOUND_ALLOWED_NETWORKS", "OUTBOUND_ALLOWED_HOSTS", "MCP_ALLOWED_NETWORKS", "MCP_ALLOWED_HOSTS",
             "BROWSER_ALLOWED_NETWORKS", "BROWSER_ALLOWED_HOSTS", "BROWSER_ALLOWED_PORTS", "BROWSER_ALLOWED_PRIVATE_PORTS",
             "MAIL_ALLOW_PRIVATE_CIDRS", "OUTBOUND_GUARD_MODE")

    def __init__(self, env):
        self.env = env or {}

    def __enter__(self):
        self.saved = {k: os.environ.pop(k, None) for k in self.NAMES}
        e = self.env
        csv = lambda k: ",".join(str(x) for x in e.get(k, []))  # noqa: E731
        m = {"OUTBOUND_ALLOWED_NETWORKS": csv("networks"), "OUTBOUND_ALLOWED_HOSTS": csv("hosts"),
             "BROWSER_ALLOWED_NETWORKS": csv("networks"), "BROWSER_ALLOWED_HOSTS": csv("hosts"),
             "BROWSER_ALLOWED_PORTS": csv("ports"), "BROWSER_ALLOWED_PRIVATE_PORTS": csv("private_ports"),
             "MAIL_ALLOW_PRIVATE_CIDRS": csv("networks")}
        for k, v in m.items():
            if v:
                os.environ[k] = v
        return self

    def __exit__(self, *a):
        for k, v in self.saved.items():
            os.environ.pop(k, None)
            if v is not None:
                os.environ[k] = v


def _py():
    from brain_core import mail_check, netguard
    from browser_agent import netpolicy
    from code_runner import netguard as cr
    return netguard, netpolicy, mail_check, cr


def ev_python(c, mods):
    netguard, netpolicy, mail_check, cr = mods
    k, out = c["kind"], {}
    only = c["only"]
    dns = c.get("dns") or {}

    def resolver(h, p):
        if h in dns:
            return list(dns[h])
        try:                                   # getaddrinfo returns an IP literal as it is
            ipaddress.ip_address(h)
            return [h]
        except ValueError:
            raise OSError("no such host")

    with Env(c.get("env")):
        netguard.RESOLVER = resolver
        netpolicy.RESOLVER = resolver
        if k == "ip":
            host, port = c.get("host", H), c.get("port", 443)
            if "outbound" in only:
                try:
                    netguard.check_ip(c["input"], host, c.get("allowlist", True))
                    out["outbound"] = "allow"
                except netguard.BlockedURL:
                    out["outbound"] = "block"
            if "browser" in only:
                try:
                    netpolicy.check_ip(c["input"], host, port)
                    out["browser"] = "allow"
                except netpolicy.Blocked:
                    out["browser"] = "block"
            if "mail" in only:
                out["mail"] = _mail(mail_check, host, port, lambda h, p: [c["input"]])
        elif k == "resolve":
            host, port = c["host"], c["port"]
            if "outbound" in only:
                out["outbound"] = _outbound_vet(netguard, _host_url(host, port))
            if "browser" in only:
                try:
                    netpolicy.resolve(host, port)
                    out["browser"] = "allow"
                except netpolicy.Blocked:
                    out["browser"] = "block"
            if "mail" in only:
                out["mail"] = _mail(mail_check, host, port, resolver)
        elif k == "url":
            if "outbound" in only:
                out["outbound"] = _outbound_vet(netguard, c["input"])
        elif k == "redirect":
            try:
                base = netguard.vet_sync(c["base"])
                out["outbound"] = "allow" if netguard.same_origin(base, c["location"]) else "block"
            except netguard.BlockedURL:
                out["outbound"] = "block"
        elif k == "download":
            out["download"] = "allow" if cr.public_url(c["input"], c["hosts"]) else "block"
    return out


def _host_url(host, port):
    h = host if (host.startswith("[") or ":" not in host) else f"[{host}]"
    return f"https://{h}:{port}/"


def _outbound_vet(netguard, u):
    try:
        netguard.vet_sync(u)
        return "allow"
    except netguard.BlockedURL:
        return "block"


def _mail(mail_check, host, port, resolver):
    try:
        mail_check.pin(host, port, resolver, mail_check.default_policy)
        return "allow"
    except mail_check._Code:
        return "block"


def ev_eripi(cases):
    """eri-pi through node (type stripping): isPrivateAddress and checkUrl."""
    rows = []
    for i, c in enumerate(cases):
        if "eripi" in c["only"]:
            rows.append({"i": i, "kind": c["kind"], "input": c["input"], "dns": c.get("dns") or {}})
    js = (
        "import {isPrivateAddress} from %s;import {checkUrl} from %s;"
        "const rows=JSON.parse(process.argv[1]);const out={};"
        "for(const r of rows){let v;"
        "if(r.kind==='ip'){v=isPrivateAddress(r.input)?'block':'allow';}"
        "else{const res=async(h)=>{if(h in r.dns)return r.dns[h];throw new Error('no such host');};"
        "v=(await checkUrl(r.input,res))===null?'allow':'block';}out[r.i]=v;}"
        "console.log(JSON.stringify(out));"
    ) % (json.dumps(str(ROOT / "apps/eri-cli/core/src/netguard.ts")), json.dumps(str(ROOT / "apps/eri-cli/core/src/web.ts")))
    r = subprocess.run(["node", "--input-type=module", "-e", js, json.dumps(rows)], capture_output=True, text=True)
    if r.returncode:
        sys.exit("node failed: " + r.stderr[-2000:])
    return {int(k): v for k, v in json.loads(r.stdout).items()}


def build():
    mods = _py()
    ts = ev_eripi(CASES)
    lines = []
    for n, c in enumerate(CASES):
        c = dict(c)
        c["id"] = n
        exp = ev_python(c, mods)
        if n in ts:
            exp["eripi"] = ts[n]
        only = c.pop("only")
        c["expect"] = {p: exp.get(p, "n/a") for p in PROFILES if p in exp or p in only}
        for p in PROFILES:
            c["expect"].setdefault(p, "n/a")
        live = {v for p, v in c["expect"].items() if v != "n/a" and p != "download"}
        if len(live) > 1:
            c["diverge"] = ",".join(f"{p}={v}" for p, v in c["expect"].items() if v != "n/a")
        lines.append(json.dumps(c, sort_keys=True, ensure_ascii=True))
    return "\n".join(lines) + "\n"


def main():
    if sys.version_info[:2] != (3, 14) and "--any-python" not in sys.argv:
        sys.exit(f"run with the python of the image (3.14), not {sys.version.split()[0]} (or pass --any-python)")
    body = build()
    if "--check" in sys.argv:
        if not OUT.exists() or OUT.read_text() != body:
            sys.exit("cases.jsonl is stale: run gen.py")
        return
    OUT.write_text(body)
    n = body.count("\n")
    d = sum(1 for line in body.splitlines() if '"diverge"' in line)
    print(f"{n} cases, {d} where the profiles differ -> {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
