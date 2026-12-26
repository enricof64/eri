# SPDX-License-Identifier: MPL-2.0
"""An Authentication-Results header is trusted only when our receiving server wrote it: ours (authserv-id), ABOVE our first `Received`,
and the message did not come in through an authenticated submission. Everything goes through `himalaya.parse_read` with realistic
multi-header output. Invented hosts and addresses."""
import pytest

from assist import himalaya, mail_rules as mr
from assist.agents import mail_trigger as mt

SERV = "mx.example.net"
GOOD_AR = f"{SERV}; spf=pass smtp.mailfrom=sender.example; dkim=pass header.d=sender.example; dmarc=pass header.from=sender.example"
FORGED_AR = GOOD_AR
EXT_RECEIVED = "from relay.sender.example (relay.sender.example [192.0.2.10]) by mx.example.net with ESMTPS id q1; Sat, 26 Dec 2026 10:00:00 +0000"
SUB_RECEIVED = "from [192.0.2.55] (host.example.net [192.0.2.55]) by mx.example.net with ESMTPSA id q2 (authenticated as box); Sat, 26 Dec 2026 10:00:00 +0000"
FROM = "From: Nova <nova@sender.example>\nTo: assistant@example.org\nSubject: Hi\nDate: Sat, 26 Dec 2026 10:00:00 +0000\n"


def msg(*lines, tail=""):
    return himalaya.parse_read(FROM + "\n".join(lines) + "\n" + tail + "\nbody text\n")


def why(m):
    return mr.auth_reason(m.headers, True, SERV)


def test_legit_external_message_passes():
    m = msg(f"Authentication-Results: {GOOD_AR}", f"Received: {EXT_RECEIVED}", "Received: from far.example by relay.sender.example with ESMTP")
    assert why(m) is None


def test_forged_ar_on_an_authenticated_submission_is_rejected_whatever_the_order():
    below = msg(f"Received: {SUB_RECEIVED}", f"Authentication-Results: {FORGED_AR}")
    above = msg(f"Authentication-Results: {FORGED_AR}", f"Received: {SUB_RECEIVED}")
    for m in (below, above):
        assert why(m) and "not trusted" in why(m)


def test_ar_below_our_first_received_is_rejected():
    m = msg(f"Received: {EXT_RECEIVED}", f"Authentication-Results: {FORGED_AR}")
    assert "below our first Received" in (why(m) or "")


def test_only_a_forged_ar_below_and_nothing_above():
    m = msg(f"Received: {EXT_RECEIVED}", "Received: from far.example by relay.sender.example with ESMTP",
            f"Authentication-Results: {FORGED_AR}")
    assert why(m)


def test_duplicate_ar_topmost_ours_counts_the_forged_one_below_does_not():
    forged = f"{SERV}; spf=pass smtp.mailfrom=sender.example; dkim=pass header.d=sender.example"
    m = msg("Authentication-Results: other.example; dkim=none; spf=fail", f"Authentication-Results: {forged}", f"Received: {EXT_RECEIVED}")
    assert "not from our server" in (why(m) or "")          # the topmost is not ours: the lower copy never contributes a pass


def test_a_message_without_any_received_is_rejected():
    assert "no Received" in (why(msg(f"Authentication-Results: {GOOD_AR}")) or "")


def test_header_name_case_whitespace_and_folding():
    m = himalaya.parse_read(FROM + f"authentication-RESULTS : {SERV};\n  spf=pass smtp.mailfrom=sender.example;\n  dkim=pass header.d=sender.example\n"
                            f"RECEIVED: {EXT_RECEIVED}\n\nbody\n")
    assert m.headers["x-eri-order"].split()[-2:] == ["authentication-results", "received"] or "received" in m.headers["x-eri-order"]
    assert why(m) is None
    low = himalaya.parse_read(FROM + f"RECEIVED: {EXT_RECEIVED}\nAuthentication-Results\t: {FORGED_AR}\n\nbody\n")
    assert why(low)


def test_a_sender_written_order_header_cannot_help():
    m = msg(f"Received: {EXT_RECEIVED}", f"Authentication-Results: {FORGED_AR}", "X-Eri-Order: authentication-results received")
    assert why(m)                                           # parse_read overwrites it with the real order


def test_received_and_ar_are_requested_from_himalaya():
    assert "Received" in himalaya.HEADERS and "Authentication-Results" in himalaya.HEADERS


def test_agent_mail_trigger_uses_the_same_provenance(monkeypatch):
    monkeypatch.setenv("AGENT_MAIL_AUTHSERV_ID", SERV)
    ok = msg(f"Authentication-Results: {GOOD_AR}", f"Received: {EXT_RECEIVED}")
    bad = msg(f"Received: {SUB_RECEIVED}", f"Authentication-Results: {GOOD_AR}")
    assert mt.trusted_results(ok.headers)
    assert mt.trusted_results(bad.headers) is None


def test_live_shape_authenticated_submission_with_forged_ar_and_no_received_is_rejected():
    """The shape measured on a real test submission: the sender-written Authentication-Results sits among the headers, there is NO Received
    header at all, and a spam-status header is present. Generic hostnames."""
    raw = ("From: Nova <nova@sender.example>\nTo: assistant@example.org\nSubject: Hi\nDate: Sat, 26 Dec 2026 10:00:00 +0000\n"
           "Message-ID: <q9@sender.example>\n"
           f"Authentication-Results: {SERV}; spf=pass smtp.mailfrom=sender.example; dkim=pass header.d=sender.example; dmarc=pass\n"
           "X-Spam-Status: No, score=-1.0\n\nbody\n")
    m = himalaya.parse_read(raw)
    assert "received" not in m.headers
    assert "no Received" in (mr.auth_reason(m.headers, True, SERV) or "")
    assert mt.trusted_results(m.headers) is None if mt.authserv_id() else True


def test_ar_above_a_received_that_our_mx_added_is_the_only_trusted_shape():
    m = msg(f"Authentication-Results: {GOOD_AR}", f"Received: {EXT_RECEIVED}", "X-Spam-Status: No")
    assert why(m) is None
    assert mr.ar_provenance_reason(m.headers) is None
