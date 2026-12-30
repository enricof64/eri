# SPDX-License-Identifier: MPL-2.0
"""Hardening of how a mail's sender is trusted: the Authentication-Results grammar, the pinned authserv-id, the hop that wrote our trace,
the cheap-first raw export, the argv tokens. Invented hosts and addresses; the inputs only exercise the parser."""
import asyncio
import os
import stat

import pytest

from assist import himalaya, mail_autoreply as ma, mail_rules as mr

SERV = "mx.example.net"
RECEIVED = f"from relay.example (relay.example [192.0.2.10]) by {SERV} with ESMTPS id q1; Sat, 26 Dec 2026 10:00:00 +0000"
GOOD = f"{SERV}; spf=pass smtp.mailfrom=sender.example; dkim=pass header.d=sender.example"


def hs(ar=GOOD, received=RECEIVED, frm="Nova <nova@sender.example>"):
    h = {"from": frm, "received": received, "x-eri-order": "received authentication-results from"}
    if ar is not None:
        h["authentication-results"] = ar
    return h


# ── RFC 8601 grammar ──────────────────────────────────────────────────────────

def test_the_stamp_is_read_by_its_grammar():
    serv, res = mr.parse_authres('mx.example.net 1; spf=pass (domain ok) smtp.mailfrom="nova@sender.example"; dkim=fail reason="x" header.d=sender.example')
    assert serv == "mx.example.net"
    assert res[0] == ("spf", "pass", {"smtp.mailfrom": "nova@sender.example"})
    assert res[1][:2] == ("dkim", "fail") and res[1][2]["header.d"] == "sender.example"


def test_a_pass_inside_a_comment_or_a_value_is_not_a_result():
    h = hs(f"{SERV}; spf=fail smtp.mailfrom=sender.example (dkim=pass header.d=sender.example); dkim=none")
    assert mr.auth_reason(h, True, SERV)                                    # the "pass" in the comment never counts
    h = hs(f'{SERV}; dkim=fail header.d="x; dkim=pass header.d=sender.example"; spf=none')
    assert mr.auth_reason(h, True, SERV)


def test_a_pass_without_a_domain_property_is_not_aligned():
    assert mr.auth_reason(hs(f"{SERV}; dkim=pass"), True, SERV)
    assert mr.auth_reason(hs(f"{SERV}; spf=pass"), True, SERV)
    assert mr.auth_reason(hs(f"{SERV}; dkim=pass header.d=sender.example"), True, SERV) is None


def test_an_unaligned_domain_is_rejected_and_a_subdomain_is_not():
    assert mr.auth_reason(hs(f"{SERV}; dkim=pass header.d=other.example"), True, SERV)
    assert mr.auth_reason(hs(f"{SERV}; dkim=pass header.d=mail.sender.example"), True, SERV) is None


# ── no pinned id, no pass ─────────────────────────────────────────────────────

def test_without_our_authserv_id_no_pass_is_believed():
    assert "authserv-id" in (mr.auth_reason(hs(), True, "") or "")
    assert mr.auth_reason(hs(), False, "") is None                          # the explicit relaxed mode keeps its old meaning


# ── the hop that wrote our trace ──────────────────────────────────────────────

def test_the_owner_level_needs_our_own_mx_named(monkeypatch):
    monkeypatch.delenv("MAIL_AUTOREPLY_MX_HOSTS", raising=False)
    assert "MAIL_AUTOREPLY_MX_HOSTS" in (mr.auth_reason(hs(), True, SERV, strict_hop=True) or "")      # default: fail closed
    assert mr.auth_reason(hs(), True, SERV) is None                                                 # the secretary level is not affected
    monkeypatch.setenv("MAIL_AUTOREPLY_MX_HOSTS", SERV)
    assert mr.auth_reason(hs(), True, SERV, strict_hop=True) is None


def test_a_stamp_after_a_hop_we_do_not_control_is_not_ours(monkeypatch):
    monkeypatch.setenv("MAIL_AUTOREPLY_MX_HOSTS", SERV)
    other = RECEIVED.replace(f"by {SERV}", "by relay.elsewhere.example")
    assert "not written by our own server" in (mr.auth_reason(hs(received=other), True, SERV, strict_hop=True) or "")
    sneaky = f"from relay.example (by {SERV} fake) by relay.elsewhere.example with ESMTP"                # a comment cannot name our host
    assert mr.auth_reason(hs(received=sneaky), True, SERV, strict_hop=True)


def test_the_trust_table_uses_the_strict_hop(monkeypatch):
    import json
    from assist import mail_assistants as MA
    monkeypatch.setenv("MAIL_ASSISTANTS", json.dumps({"assistants": [{"person": "ana", "name": "Nova", "account": "assistant", "aliases": [],
                                                                         "owner_addresses": ["nova@sender.example"]}]}))
    a = MA.for_account("assistant")
    monkeypatch.delenv("MAIL_AUTOREPLY_MX_HOSTS", raising=False)
    assert MA.trust_of(a, hs(), "nova@sender.example", authserv=SERV).level == MA.STRANGER
    monkeypatch.setenv("MAIL_AUTOREPLY_MX_HOSTS", SERV)
    assert MA.trust_of(a, hs(), "nova@sender.example", authserv=SERV).level == MA.OWNER


# ── raw export: only when needed; a failure clears the weaker headers ─────────

def test_a_failed_or_skipped_export_clears_every_trace_header(monkeypatch):
    async def boom(*a, **k):
        raise himalaya.MailError("no export")
    monkeypatch.setattr(himalaya, "raw_headers", boom)
    m = himalaya.Message(headers=hs(), body="x", attachments=[])
    m = asyncio.run(himalaya.add_raw_trace("eri", "1", m))
    assert not any(k in m.headers for k in ("received", "authentication-results", "x-eri-order"))
    assert mr.auth_reason(m.headers, True, SERV)
    big = himalaya.Message(headers=hs(), body="x" * (himalaya.RAW_EXPORT_MAX_BODY + 1), attachments=[])
    calls = []

    async def spy(*a, **k):
        calls.append(1)
        return ""
    monkeypatch.setattr(himalaya, "raw_headers", spy)
    big = asyncio.run(himalaya.add_raw_trace("eri", "1", big))
    assert not calls and "received" not in big.headers                     # a huge message is never exported just for its trace


def test_a_stranger_the_headers_alone_discard_costs_no_export(monkeypatch):
    calls = []

    async def real(acc, mid, m, **k):
        calls.append(mid)
        return m
    monkeypatch.setattr(himalaya, "add_raw_trace", real)
    acc = himalaya.Account(name="eri", email="assistant@example.com")
    env = himalaya.Envelope(id="1", subject="s", from_addr="noreply@sender.example")
    m = himalaya.Message(headers={"from": "noreply@sender.example", "auto-submitted": "auto-generated"}, body="x", attachments=[])
    asyncio.run(ma.trace_if_needed(acc, env, m, (), {"deny": (), "allow": ()}))
    assert calls == []
    env2 = himalaya.Envelope(id="2", subject="s", from_addr="nova@sender.example")
    m2 = himalaya.Message(headers={"from": "nova@sender.example"}, body="x", attachments=[])
    asyncio.run(ma.trace_if_needed(acc, env2, m2, (), {"deny": (), "allow": ()}))
    assert calls == ["2"]                                                  # a plain sender that may be answered needs its provenance
    asyncio.run(ma.trace_if_needed(acc, env2, m2, (), {"deny": ("sender.example",), "allow": ()}))
    assert calls == ["2"]                                                  # a denied one does not


# ── caps and cooldown ─────────────────────────────────────────────────────────

def test_the_cooldown_key_ignores_what_the_sender_wrote_in_references():
    env = himalaya.Envelope(id="1", subject="Re: Hello there", from_addr="nova@sender.example")
    a = ma._thread({"from": "nova@sender.example", "message-id": "<a@x>", "references": "<victim-root@elsewhere>"}, env)
    b = ma._thread({"from": "Nova+x@Sender.example", "message-id": "<b@x>", "references": "<other@elsewhere>"}, env)
    assert a == b == "nova@sender.example|hello there"                     # a new Message-ID per mail dodges nothing, a named root poisons nothing


# ── argv tokens ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("args", [
    ["envelope", "list", "--account", "--help"], ["envelope", "list", "--account", "a b"], ["envelope", "list", "--account", "x\ny"],
    ["envelope", "list", "--account", "eri", "--folder", "-x"], ["envelope", "list", "--account", "eri", "--folder", " INBOX"],
    ["envelope", "list", "--account", "eri", "--folder", "IN\nBOX"], ["envelope", "list", "--account", "", "--folder", "INBOX"]])
def test_account_and_folder_tokens_are_validated(args):
    with pytest.raises(himalaya.MailError):
        himalaya._check_argv(args)


def test_ordinary_account_and_folder_names_still_pass():
    himalaya._check_argv(["envelope", "list", "--account", "eri", "--folder", "INBOX"])
    himalaya._check_argv(["envelope", "list", "--account", "work.mail", "--folder", "[Gmail]/Sent Mail"])


# ── state files are private ───────────────────────────────────────────────────

def test_the_secretary_state_file_is_private(tmp_path):
    p = str(tmp_path / "s.json")
    ma._save(p, {"seen": {}, "threads": {}, "senders": {}})
    assert stat.S_IMODE(os.stat(p).st_mode) == 0o600


# ── the connecting address of our own Received line ──────────────────────────

def rec_from(ip, host=SERV):
    return f"from relay.example (relay.example [{ip}]) by {host} with ESMTP id q1; Sat, 26 Dec 2026 10:00:00 +0000"


@pytest.mark.parametrize("ip", ["10.1.2.3", "172.20.0.5", "192.168.1.9", "127.0.0.1", "169.254.1.1", "100.64.3.4", "::1", "fd00::5", "fe80::1"])
def test_mail_handed_in_from_our_own_networks_never_grants_a_privileged_level(monkeypatch, ip):
    """Our MX wrote its `Received:` but no stamp of its own; a stamp with our id was written by the connecting host."""
    monkeypatch.setenv("MAIL_AUTOREPLY_MX_HOSTS", SERV)
    assert "own networks" in (mr.auth_reason(hs(received=rec_from(ip)), True, SERV, strict_hop=True) or "")
    assert mr.auth_reason(hs(received=rec_from(ip)), True, SERV) is None            # the secretary level never looked at it


def test_a_public_or_documentation_source_is_fine_and_an_unparsable_one_is_not(monkeypatch):
    monkeypatch.setenv("MAIL_AUTOREPLY_MX_HOSTS", SERV)
    for ip in ("192.0.2.10", "203.0.113.7", "2001:db8::1", "IPv6:2001:db8::2"):
        assert mr.auth_reason(hs(received=rec_from(ip)), True, SERV, strict_hop=True) is None, ip
    for bad in (f"from relay.example by {SERV} with ESMTP", rec_from("not-an-ip"), rec_from("")):
        assert mr.auth_reason(hs(received=bad), True, SERV, strict_hop=True), bad


def test_the_operator_can_name_the_edge_that_hides_the_real_source(monkeypatch):
    monkeypatch.setenv("MAIL_AUTOREPLY_MX_HOSTS", SERV)
    monkeypatch.setenv("MAIL_AUTOREPLY_TRUSTED_RELAYS", "172.20.0.0/24")
    assert mr.auth_reason(hs(received=rec_from("172.20.0.5")), True, SERV, strict_hop=True) is None
    assert mr.auth_reason(hs(received=rec_from("172.21.0.5")), True, SERV, strict_hop=True)


def test_a_sender_written_name_in_the_helo_cannot_stand_for_the_connecting_address(monkeypatch):
    monkeypatch.setenv("MAIL_AUTOREPLY_MX_HOSTS", SERV)
    line = f"from [192.0.2.55] (relay.example [10.9.9.9]) by {SERV} with ESMTP id q1"       # the HELO claims a public literal, the real source is private
    assert "own networks" in (mr.auth_reason(hs(received=line), True, SERV, strict_hop=True) or "")


def test_unset_mx_hosts_is_a_configuration_gap_not_a_verdict(monkeypatch, tmp_path):
    import json
    from assist import mail_assistants as MA, mail_intake as mi
    monkeypatch.delenv("MAIL_AUTOREPLY_MX_HOSTS", raising=False)
    monkeypatch.setenv("MAIL_ASSISTANTS", json.dumps({"assistants": [{"person": "ana", "name": "Nova", "account": "assistant", "aliases": [],
                                                                         "owner_addresses": ["nova@sender.example"]}]}))
    t = MA.trust_of(MA.for_account("assistant"), hs(), "nova@sender.example", authserv=SERV)
    assert t.level == MA.STRANGER and "not enforced" in t.reason
    monkeypatch.setenv("MAIL_OWNER_ADDRESSES", "ana=nova@sender.example")
    monkeypatch.setenv("MAIL_INTAKE_MODE", "dry_run")
    monkeypatch.setenv("MAIL_INTAKE_STATE", str(tmp_path / "i.json"))
    acc = himalaya.Account(name="eri", email="assistant@example.com")
    env = himalaya.Envelope(id="1", subject="s", from_addr="nova@sender.example")
    msg = himalaya.Message(headers=hs(), body="x", attachments=[])
    st = asyncio.run(mi.try_handle(acc, env, msg, dry=True, out={}, item={}, authserv=SERV))
    assert st[0] == "deferred" and "MAIL_AUTOREPLY_MX_HOSTS" in st[1]       # kept for the run after the fix, never dropped for good


# ── connecting address of a real (nested-comment) Received line ───────────────

REAL = ("from mail-out.example.org (mail-out.example.org [203.0.113.7] (AS64500 Example Net, ZZ)) "
        "(using TLSv1.3 with cipher TLS_AES_256_GCM_SHA384 (256/256 bits)) by mx.example.net (Stalwart SMTP) "
        "with ESMTPS id 123456; Wed, 30 Dec 2026 01:00:00 +0000")


def test_nested_comment_received_line_parses_the_connecting_ip(monkeypatch):
    import ipaddress
    monkeypatch.setenv("MAIL_AUTOREPLY_MX_HOSTS", SERV)
    assert mr._connecting_ip(REAL) == ipaddress.ip_address("203.0.113.7")
    assert mr.hop_reason(hs(received=REAL)) is None
    assert mr.auth_reason(hs(received=REAL), True, SERV, strict_hop=True) is None


def test_nested_line_with_another_by_host_or_private_address_is_refused(monkeypatch):
    monkeypatch.setenv("MAIL_AUTOREPLY_MX_HOSTS", SERV)
    assert mr.hop_reason(hs(received=REAL.replace("by mx.example.net", "by other.example.net"))) is not None
    assert "own networks" in mr.hop_reason(hs(received=REAL.replace("203.0.113.7", "192.168.1.5")))
    monkeypatch.setenv("MAIL_AUTOREPLY_TRUSTED_RELAYS", "192.168.1.0/24")
    assert mr.hop_reason(hs(received=REAL.replace("203.0.113.7", "192.168.1.5"))) is None


def test_ip_only_in_the_nested_asn_comment_or_later_groups_is_not_taken():
    import ipaddress
    assert mr._connecting_ip("from a.example.org (a.example.org (AS64500 [203.0.113.9], ZZ)) by mx.example.net") is None
    forged = "from a.example.org (a.example.org [198.51.100.4]) (using TLS [10.0.0.1]) by mx.example.net (x [10.0.0.2])"
    assert mr._connecting_ip(forged) == ipaddress.ip_address("198.51.100.4")
    # the real address is the last bracket at the group's own level
    assert mr._connecting_ip("from h (h [10.9.9.9] [203.0.113.7] (AS64500 [192.0.2.1])) by mx") == ipaddress.ip_address("203.0.113.7")


def test_ipv6_literal_and_folded_whitespace():
    import ipaddress
    assert mr._connecting_ip("from h.example.org (h.example.org [IPv6:2001:db8::1])\r\n\tby mx.example.net") == ipaddress.ip_address("2001:db8::1")
    assert mr._connecting_ip("from h.example.org\r\n\t(h.example.org\r\n [203.0.113.7]\r\n (AS64500 Net))") == ipaddress.ip_address("203.0.113.7")


@pytest.mark.parametrize("line", [
    "from h (h [203.0.113.7] (AS64500 x) by mx.example.net",      # unbalanced open
    "from h (h [203.0.113.7])) by mx.example.net",                 # unbalanced close
    "from x) (y [203.0.113.7]) by mx.example.net",                 # forged close in the HELO
    "by mx.example.net with ESMTPS (x [203.0.113.7])",             # no from
    "from h by mx.example.net",                                     # no group
    "", "from",
])
def test_malformed_received_lines_give_none(line):
    assert mr._connecting_ip(line) is None
