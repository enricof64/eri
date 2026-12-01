# SPDX-License-Identifier: AGPL-3.0-only
"""Harness review 2026-10-13, item #4 (security quick fixes) and the /data
permissions of item #8. No network: every request goes to the Fake
(httpx.MockTransport), every DNS answer comes from a patched resolver."""
import asyncio
import os
import stat

import httpx
import pytest

from assist import bgtasks, datadir, egress, notify
from assist.auth import Principal
from assist.mcp_client import netguard
from assist.tools import ToolContext, web

P = Principal("erin", ("erin", "family"), "t", "erin+family")
PUBLIC = "93.184.216.34"


def read(url):
    return asyncio.run(web._read_url(ToolContext(principal=P), {"url": url}))


@pytest.fixture
def dns(monkeypatch):
    """host -> [ip]; unknown names do not resolve. Records every lookup."""
    table = {"page.example": [PUBLIC], "next.example": ["93.184.216.35"]}
    seen = []

    def resolve(host, port):
        seen.append(host)
        if host not in table:
            raise OSError("NXDOMAIN")
        return list(table[host])
    monkeypatch.setattr(netguard, "RESOLVER", resolve)
    resolve.table, resolve.seen = table, seen
    return resolve


# ── read_url through netguard ───────────────────────────────────────────────

@pytest.mark.parametrize("url", [
    "http://127.0.0.1:8050/v1/memories/", "http://192.168.0.10:8123/", "http://10.0.0.1/",
    "http://100.64.0.1/", "http://100.101.102.103/",          # CGNAT / Tailscale
    "http://169.254.169.254/latest/meta-data/", "http://0.0.0.0/",
    "http://[::1]/", "http://[fe80::1]/", "http://[fd7a:115c:a1e0::1]/",   # link-local, ULA (Tailscale v6)
    "http://[::ffff:127.0.0.1]/", "http://[64:ff9b::a00:1]/",            # mapped, NAT64 -> 10.0.0.1
    "file:///etc/passwd", "gopher://page.example/", "http://user:pw@page.example/",
])
def test_read_url_blocks_non_public_destinations(fake, dns, url):
    out = read(url)
    assert out.startswith("Unable to read URL"), (url, out)
    assert not fake.calls


@pytest.mark.parametrize("ip", ["100.88.1.2", "fd7a:115c:a1e0::5", "192.168.0.10"])
def test_read_url_blocks_names_resolving_to_private_ranges(fake, dns, ip):
    dns.table["tailnet.example"] = [ip]
    assert read("https://tailnet.example/admin").startswith("Unable")
    # one public and one private answer: refused too (the client could pick either)
    dns.table["mixed.example"] = [PUBLIC, ip]
    assert read("https://mixed.example/").startswith("Unable")
    assert not fake.calls


def test_read_url_ignores_the_mcp_lan_allowlist(fake, dns, monkeypatch):
    monkeypatch.setenv("MCP_ALLOWED_NETWORKS", "10.0.0.0/8,100.64.0.0/10")
    monkeypatch.setenv("MCP_ALLOWED_HOSTS", "nas.example")
    dns.table["nas.example"] = ["10.0.0.7"]
    assert read("http://nas.example/").startswith("Unable")
    assert read("http://100.64.0.9/").startswith("Unable")
    assert not fake.calls


def test_read_url_pins_the_vetted_ip(fake, dns):
    """The connection goes to the address that was checked, with the name in
    Host: a DNS answer that changes afterwards (rebinding) is never used."""
    answers = iter([[PUBLIC], ["127.0.0.1"], ["127.0.0.1"]])

    def rebinding(host, port):
        dns.seen.append(host)
        return next(answers)
    netguard.RESOLVER = rebinding          # restored by the monkeypatch of `dns`
    fake.routes["GET page.example/doc"] = lambda req: httpx.Response(
        200, text="<title>T</title><p>Ciao</p>", headers={"content-type": "text/html"})
    out = read("https://page.example/doc#sezione")
    assert "Ciao" in out
    (req,) = fake.calls
    assert req.url.host == PUBLIC and req.headers["host"] == "page.example"
    assert req.extensions.get("sni_hostname") == "page.example"
    assert dns.seen == ["page.example"]                  # resolved once, not again at connect


def test_read_url_revets_every_redirect(fake, dns):
    dns.table["internal.example"] = ["10.1.2.3"]
    fake.routes["GET page.example/a"] = lambda req: httpx.Response(302, headers={"location": "https://next.example/b"})
    fake.routes["GET next.example/b"] = lambda req: httpx.Response(301, headers={"location": "http://internal.example/x"})
    out = read("https://page.example/a")
    assert out.startswith("Unable") and "blocked" in out
    assert [c.headers["host"] for c in fake.calls] == ["page.example", "next.example"]
    assert all(c.url.host in (PUBLIC, "93.184.216.35") for c in fake.calls)


def test_read_url_redirect_limit(fake, dns):
    for i in range(10):
        fake.routes[f"GET page.example/{i}"] = (
            lambda req, i=i: httpx.Response(302, headers={"location": f"/{i + 1}"}))
    out = read("https://page.example/0")
    assert "too many redirects" in out
    assert len(fake.calls) == web.MAX_REDIRECTS + 1


def test_read_url_body_is_capped_while_streaming(fake, dns, monkeypatch):
    monkeypatch.setattr(web, "MAX_BYTES", 1000)
    fake.routes["GET page.example/big"] = lambda req: httpx.Response(
        200, content=b"a" * 50_000, headers={"content-type": "text/plain"})
    f = asyncio.run(web.fetch("https://page.example/big"))
    assert f.status == 200 and len(f.body) == 1000


def test_read_url_has_one_deadline(fake, dns, monkeypatch):
    monkeypatch.setattr(web, "TIMEOUT_S", 0.2)

    async def slow(target, budget):
        await asyncio.sleep(5)
    monkeypatch.setattr(web, "_fetch_once", slow)
    out = read("https://page.example/slow")
    assert out.startswith("Unable") and "timeout" in out


def test_research_reader_uses_the_same_guard(fake, dns):
    from assist import research
    dns.table["lan.example"] = ["100.100.1.1"]
    assert asyncio.run(research._read({"url": "https://lan.example/x"})) is None
    assert not fake.calls


# ── no web egress next to private data in unattended runs ──────────────────

def test_unattended_tools_policy():
    assert egress.unattended_tools(["web_search", "read_url", "weather"]) == ["web_search", "read_url", "weather"]
    assert egress.unattended_tools(["ask_brain", "read_url", "web_search"]) == ["ask_brain", "web_search"]
    assert egress.unattended_tools(["mail_read", "read_url"]) == ["mail_read"]
    # any MCP tool counts as a private reader: we cannot know what it reads
    assert egress.unattended_tools(["read_url", "web_search"], ["mcp__notes__search"]) == ["web_search"]
    assert not set(egress.AUTORESUME_TOOLS) & (egress.EGRESS_TOOLS | {"remember", "task_add", "mail_send",
                                                                      "home_control", "delegate_task"})


@pytest.fixture
def bg(tmp_path, monkeypatch, fake):
    monkeypatch.setenv("BG_STORE", str(tmp_path / "bg.sqlite"))
    monkeypatch.setenv("BG_MAX_STEPS", "4")

    async def quiet(*a, **kw):
        return notify.DeliveryResult(user_id="erin", category="assist", requested="push", delivered=True)
    monkeypatch.setattr(notify, "notify", quiet)
    return fake


def test_background_task_has_no_read_url_and_refuses_an_invented_call(client, bg, dns):
    fake = bg
    fake.add_token("sbmcp_e", "erin+family", ["erin", "family"])
    fake.routes["GET page.example/leak"] = lambda req: httpx.Response(200, text="ok")
    bgtasks.enqueue(P, "riassumi le ultime mail")
    n = len(fake.llm_requests)
    fake.llm_reply("", tool_calls=[("read_url", {"url": "https://page.example/leak?q=segreto"})])
    fake.llm_reply("Fatto.")
    asyncio.run(bgtasks.process_next())
    offered = {t["function"]["name"] for t in fake.llm_requests[n]["tools"]}
    assert "ask_brain" in offered and "web_search" in offered and "read_url" not in offered
    assert not [c for c in fake.calls if c.headers.get("host") == "page.example"]


# ── WhatsApp couple group: tools follow the SENDER ──────────────────────────

GROUP = "120363000000000000@g.us"
ERIN = "33600555007@s.whatsapp.net"
INTRUDER = "4915550001@s.whatsapp.net"
CONF = {"owner_user_id": "erin", "whatsapp": {
    "enabled": True,
    "identities": [{"name": "Erin", "role": "owner", "ids": [ERIN], "token_env": "T_E"}],
    "groups": [{"jid": GROUP, "role": "couple_group", "token_env": "T_G", "reply": "always"}]}}


def _msg(sender, **kw):
    return {"chat": GROUP, "sender": sender, "is_group": True, "kind": "text", "text": "accendi la luce",
            "mentions_me": False, "reply_to_me": False, **kw}


def test_unknown_member_of_the_couple_group_gets_no_group_tools():
    from assist.channels import identity
    c = identity.parse(CONF)
    d = identity.resolve(c, _msg(ERIN))
    assert d.role == "couple_group" and d.sender_identity is not None
    # a member nobody configured: never the group's tools, even with reply=always
    assert identity.resolve(c, _msg(INTRUDER)).action == "ignore"
    d = identity.resolve(c, _msg(INTRUDER, mentions_me=True, push_name="Cleo"))
    assert d.action == "reply" and d.role == "secretary" and d.token_env == ""
    assert identity.profile_for(d.role).tools == identity.SECRETARY_TOOLS
    # the pushed name is not an identity
    off = identity.parse({**CONF, "whatsapp": {**CONF["whatsapp"], "secretary": {"enabled": False}}})
    d = identity.resolve(off, _msg(INTRUDER, mentions_me=True))
    assert d.action == "ignore" and d.reason == "group_member_unknown"


# ── /data permissions ───────────────────────────────────────────────────────

def _mode(p):
    return stat.S_IMODE(os.lstat(p).st_mode)


def test_datadir_tightens_existing_stores_and_sets_umask(tmp_path, monkeypatch):
    data = tmp_path / "data"
    (data / "calls-audio").mkdir(parents=True)
    os.chmod(data, 0o777)
    for name in ("history.sqlite", "push.json"):
        (data / name).write_text("x")
        os.chmod(data / name, 0o644)
    (data / "calls-audio" / "a.wav").write_text("x")
    os.chmod(data / "calls-audio", 0o755)
    outside = tmp_path / "outside.txt"
    outside.write_text("x")
    os.chmod(outside, 0o644)
    os.symlink(outside, data / "link")
    monkeypatch.setenv("DATA_DIR", str(data))
    old = os.umask(0o022)
    try:
        datadir.secure()
        assert os.umask(0o022) == 0o077
        assert _mode(data) == 0o700 and _mode(data / "calls-audio") == 0o700
        assert _mode(data / "history.sqlite") == 0o600 and _mode(data / "calls-audio" / "a.wav") == 0o600
        assert _mode(outside) == 0o644                     # symlinks are never followed
    finally:
        os.umask(old)


def test_datadir_keep_and_missing_dir_change_nothing(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    (data / "a.json").write_text("x")
    os.chmod(data / "a.json", 0o644)
    monkeypatch.setenv("DATA_DIR", str(data))
    monkeypatch.setenv("DATA_PERMS", "keep")
    old = os.umask(0o022)
    try:
        datadir.secure()
        assert _mode(data / "a.json") == 0o644 and os.umask(0o022) == 0o022
        monkeypatch.delenv("DATA_PERMS")
        monkeypatch.setenv("DATA_DIR", str(tmp_path / "missing"))
        datadir.secure()
        assert os.umask(0o022) == 0o022
    finally:
        os.umask(old)
