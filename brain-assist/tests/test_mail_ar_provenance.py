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


SPF = "Received-SPF: pass (mx.example.net: domain of nova@sender.example designates 192.0.2.10 as permitted sender)"


def test_real_port_25_shape_is_accepted():
    """Measured shape: our Received, then our Authentication-Results, then Received-SPF and spam headers; a sender-written copy lies below."""
    m = msg(f"Received: {EXT_RECEIVED}", f"Authentication-Results: {GOOD_AR}", SPF, "X-Spam-Status: No",
            "Received: from far.example by relay.sender.example with ESMTP",
            f"Authentication-Results: {SERV}; dkim=fail header.d=other.example; dmarc=fail")
    assert why(m) is None                                   # the TOPMOST one is read; the forged lower one never contributes


def test_forged_pass_below_a_real_fail_does_not_help():
    real_fail = f"{SERV}; spf=fail smtp.mailfrom=sender.example; dkim=none; dmarc=fail"
    m = msg(f"Received: {EXT_RECEIVED}", f"Authentication-Results: {real_fail}", SPF, f"Authentication-Results: {FORGED_AR}")
    assert why(m)                                           # still rejected: only the topmost is read


def test_forged_ar_on_an_authenticated_submission_is_rejected_whatever_the_order():
    below = msg(f"Received: {SUB_RECEIVED}", f"Authentication-Results: {FORGED_AR}")
    above = msg(f"Authentication-Results: {FORGED_AR}", f"Received: {SUB_RECEIVED}")
    for m in (below, above):
        assert why(m) and "not trusted" in why(m)


def test_ar_above_our_received_is_rejected():
    m = msg(f"Authentication-Results: {FORGED_AR}", f"Received: {EXT_RECEIVED}")
    assert "above our first Received" in (why(m) or "")


def test_another_received_between_ours_and_the_ar_is_rejected():
    m = msg(f"Received: {EXT_RECEIVED}", "Received: from far.example by relay.sender.example with ESMTP",
            f"Authentication-Results: {FORGED_AR}")
    assert "between" in (why(m) or "")


def test_known_limit_a_sender_ar_right_after_our_received_when_ours_is_missing_is_not_distinguishable():
    """Documented, not hidden: with our own header missing, a sender-written one with OUR id directly below our Received looks the same.
    The server strips sender-supplied Authentication-Results; this check is the second lock."""
    m = msg(f"Received: {EXT_RECEIVED}", f"Authentication-Results: {FORGED_AR}")
    assert why(m) is None


def test_duplicate_ar_topmost_not_ours_is_rejected():
    forged = f"{SERV}; spf=pass smtp.mailfrom=sender.example; dkim=pass header.d=sender.example"
    m = msg(f"Received: {EXT_RECEIVED}", "Authentication-Results: other.example; dkim=none; spf=fail", f"Authentication-Results: {forged}")
    assert "not from our server" in (why(m) or "")          # the topmost is not ours: the lower copy never contributes a pass


def test_a_message_without_any_received_is_rejected():
    assert "no Received" in (why(msg(f"Authentication-Results: {GOOD_AR}")) or "")


def test_header_name_case_whitespace_and_folding():
    m = himalaya.parse_read(FROM + f"RECEIVED: {EXT_RECEIVED}\nauthentication-RESULTS : {SERV};\n  spf=pass smtp.mailfrom=sender.example;\n  dkim=pass header.d=sender.example\n"
                            "\nbody\n")
    assert m.headers["x-eri-order"].split()[-2:] == ["received", "authentication-results"]
    assert why(m) is None
    above = himalaya.parse_read(FROM + f"Authentication-Results\t: {FORGED_AR}\nRECEIVED: {EXT_RECEIVED}\n\nbody\n")
    assert why(above)


def test_a_sender_written_order_header_cannot_help():
    m = msg(f"Authentication-Results: {FORGED_AR}", f"Received: {EXT_RECEIVED}", "X-Eri-Order: received authentication-results")
    assert why(m)                                           # parse_read overwrites it with the real order


def test_received_and_ar_are_requested_from_himalaya():
    assert "Received" in himalaya.HEADERS and "Authentication-Results" in himalaya.HEADERS


def test_agent_mail_trigger_uses_the_same_provenance(monkeypatch):
    monkeypatch.setenv("AGENT_MAIL_AUTHSERV_ID", SERV)
    ok = msg(f"Received: {EXT_RECEIVED}", f"Authentication-Results: {GOOD_AR}")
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


def test_received_then_our_ar_is_the_trusted_shape():
    m = msg(f"Received: {EXT_RECEIVED}", f"Authentication-Results: {GOOD_AR}", "X-Spam-Status: No")
    assert why(m) is None
    assert mr.ar_provenance_reason(m.headers) is None
