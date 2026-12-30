# SPDX-License-Identifier: MPL-2.0
"""himalaya 1.2.0 prints `Received:` with an EMPTY value for `message read --header Received` (measured on the shipped binary, synthetic
maildir message), so owner mail was always discarded as "no Received header". `read_message` now takes the trace headers from the raw
message (`message export --full`). These tests run the real parsing path with the shape the binary really prints. Invented data."""
import asyncio

import pytest

from assist import himalaya, mail_rules as mr

SERV = "mail.example.org"
RAW_OK = (f"Received: from relay.example.org (relay.example.org [192.0.2.10]) by {SERV} with ESMTPS id q1;\n"
          "\tSat, 26 Dec 2026 10:00:00 +0000\n"
          f"Authentication-Results: {SERV}; spf=pass smtp.mailfrom=sender.example; dkim=pass header.d=sender.example\n"
          "Received: from far.example by relay.example.org with ESMTP; Sat, 26 Dec 2026 09:59:00 +0000\n"
          "Received: from nova.example by far.example with ESMTP; Sat, 26 Dec 2026 09:58:00 +0000\n"
          "From: Nova <nova@sender.example>\nTo: eri@example.org\nSubject: Hi\nMessage-ID: <a1@sender.example>\n\nbody\n")


def read_out(auth_line="Authentication-Results: " + f"{SERV}; spf=pass smtp.mailfrom=sender.example; dkim=pass header.d=sender.example"):
    """What `himalaya message read --preview --header ...` really prints: Received is there but EMPTY, and only once."""
    return f"Received: \n{auth_line}\nFrom: Nova <nova@sender.example>\nSubject: Hi\n\nbody\n"


def patch(monkeypatch, read, raw):
    calls = []

    async def fake_run(args, **kw):
        calls.append(list(args))
        if tuple(args[:2]) == ("message", "read"):
            return read
        if tuple(args[:2]) == ("message", "export"):
            if raw is None:
                raise himalaya.MailError("export failed")
            with open(args[args.index("--destination") + 1], "w", encoding="utf-8") as f:
                f.write(raw)
            return "exported"
        raise AssertionError(args)
    monkeypatch.setattr(himalaya, "run", fake_run)
    return calls


def go(monkeypatch, read=None, raw=RAW_OK):
    calls = patch(monkeypatch, read or read_out(), raw)
    m = asyncio.run(himalaya.read_message("eri", "7", raw_trace=True))
    return m, calls


def why(m):
    return mr.auth_reason(m.headers, True, SERV)


def test_the_bug_the_read_output_alone_has_no_received():
    m = himalaya.parse_read(read_out())
    assert m.headers["received"] == ""
    assert "no Received header" in (mr.ar_provenance_reason(m.headers) or "")


def test_owner_mail_is_accepted_once_the_raw_trace_is_read(monkeypatch):
    m, calls = go(monkeypatch)
    assert why(m) is None
    assert m.headers["received"].count("\n") == 2                       # all 3 Received kept, topmost first, folded line unfolded
    assert m.headers["received"].startswith("from relay.example.org") and "10:00:00 +0000" in m.headers["received"].split("\n")[0]
    assert m.headers["x-eri-order"].split()[:2] == ["received", "authentication-results"]
    export = [c for c in calls if c[:2] == ["message", "export"]][0]
    assert "--full" in export and "--preview" not in export


def test_no_export_means_still_rejected(monkeypatch):
    m, _ = go(monkeypatch, raw=None)
    assert why(m)                                                          # the weaker read-output headers are NOT kept: nothing to trust
    assert "received" not in m.headers and "authentication-results" not in m.headers and "x-eri-order" not in m.headers


def test_no_received_at_all_is_rejected(monkeypatch):
    lines = [ln for ln in RAW_OK.split("\n") if not ln.startswith(("Received:", "\t"))]
    m, _ = go(monkeypatch, raw="\n".join(lines))
    assert "no Received header" in (why(m) or "")


def test_foreign_authserv_id_is_rejected(monkeypatch):
    raw = RAW_OK.replace(f"Authentication-Results: {SERV};", "Authentication-Results: evil.example;")
    m, _ = go(monkeypatch, raw=raw)
    assert why(m) == "Authentication-Results not from our server"


def test_forged_ar_below_our_stamp_never_contributes(monkeypatch):
    real_fail = RAW_OK.replace("spf=pass", "spf=fail").replace("dkim=pass", "dkim=none")
    forged = f"Authentication-Results: {SERV}; spf=pass smtp.mailfrom=sender.example; dkim=pass header.d=sender.example\n"
    raw = real_fail.replace("From: Nova", forged + "From: Nova", 1)
    m, _ = go(monkeypatch, raw=raw)
    assert why(m)                                         # topmost (ours) says fail: the lower pass is ignored


def test_forged_ar_above_our_received_is_rejected(monkeypatch):
    lines = RAW_OK.split("\n")
    raw = "\n".join([lines[2]] + [lines[0], lines[1]] + lines[3:])       # AR line moved above the first Received
    m, _ = go(monkeypatch, raw=raw)
    assert "above our first Received" in (why(m) or "")


def test_a_received_between_ours_and_the_ar_is_rejected(monkeypatch):
    lines = RAW_OK.split("\n")
    raw = "\n".join([lines[0], lines[1], lines[3], lines[2]] + lines[4:])  # Received, other Received, AR
    m, _ = go(monkeypatch, raw=raw)
    assert "between" in (why(m) or "")


def test_spoofed_owner_from_with_failing_spf_dkim_is_rejected(monkeypatch):
    raw = RAW_OK.replace("spf=pass", "spf=fail").replace("dkim=pass", "dkim=fail")
    m, _ = go(monkeypatch, raw=raw)
    assert why(m) == "SPF/DKIM/DMARC falliti"


def test_unaligned_pass_for_an_owner_from_is_rejected(monkeypatch):
    m, _ = go(monkeypatch, read=read_out().replace("nova@sender.example", "nova@gmail.example"))
    assert why(m) == "SPF/DKIM not verified or not aligned with the sender"


def test_authenticated_submission_is_rejected(monkeypatch):
    raw = RAW_OK.replace("with ESMTPS id q1", "with ESMTPSA id q1 (authenticated as box)")
    m, _ = go(monkeypatch, raw=raw)
    assert "not trusted" in (why(m) or "")


def test_a_header_looking_line_in_the_body_is_not_read():
    hs = himalaya.parse_raw_headers("From: a@example.org\n\nReceived: from evil\nAuthentication-Results: x\n")
    assert hs == [("from", "a@example.org")]


def test_export_argv_is_locked_down():
    with pytest.raises(himalaya.MailError):
        himalaya._check_argv(["message", "export", "7"])                  # the multi-part export writes a tree
    himalaya._check_argv(["message", "export", "--full", "--destination", "/tmp/x.eml", "7"])


def test_a_plain_read_never_exports(monkeypatch):
    """The read-only agent mailbox path (default) must not issue `message export`: only the intake path asks for the raw trace."""
    calls = patch(monkeypatch, read_out(), RAW_OK)
    asyncio.run(himalaya.read_message("eri", "7"))
    assert [tuple(c[:2]) for c in calls] == [("message", "read")]


def test_only_the_intake_callers_ask_for_the_raw_trace():
    import pathlib
    root = pathlib.Path(himalaya.__file__).parent
    hits = sorted(str(p.relative_to(root)) for p in root.rglob("*.py") if "add_raw_trace(" in p.read_text(encoding="utf-8") and p.name != "himalaya.py")
    assert hits == ["mail_autoreply.py"]                # the loops reach it through `ma.trace_if_needed`
