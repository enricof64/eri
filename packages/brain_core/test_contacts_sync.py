# SPDX-License-Identifier: AGPL-3.0-only
"""The per-person sync plan: who gets a pair, who is skipped and why."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from brain_core import contacts_sync as cs  # noqa: E402

BOOK = lambda url, user, pwd, book, flavor: ("https://dav.example/alice/contacts/", "")  # noqa: E731
CD = {"url": "https://dav.example", "user": "alice", "password": "pw-alice"}
MO = {"token": "tok-alice", "dav_email": "alice@example.com"}


def test_one_pair_per_person_with_their_own_monica():
    plan = cs.build_plan({"alice": CD, "bob": {**CD, "user": "bob", "password": "pw-bob", "master": "monica"}},
                         {"alice": MO, "bob": {"token": "tok-bob", "dav_email": "bob@example.com",
                                               "url": "http://monica2:80/"}}, resolver=BOOK)
    a, b = plan["pairs"]
    assert a["name"] == cs.pair_name("alice") != b["name"] and a["name"].startswith("p_")
    assert a["b"] == {"url": "http://monica:80/dav/addressbooks/alice@example.com/contacts/",
                      "username": "alice@example.com", "password": "tok-alice"}
    assert a["conflict"] == "a wins" and b["conflict"] == "b wins"
    assert b["b"]["url"].startswith("http://monica2:80/dav/addressbooks/bob@example.com/")
    assert plan["skipped"] == []


def test_nobody_is_paired_with_somebody_elses_monica():
    plan = cs.build_plan({"alice": CD, "bob": CD, "carol": CD, "dave": {"url": "https://x.example"}},
                         {"alice": MO, "carol": {"token": "t"}}, resolver=BOOK)
    assert [p["owner"] for p in plan["pairs"]] == ["alice"]
    reasons = {s["owner"]: s["reason"] for s in plan["skipped"]}
    assert reasons["bob"] == "no Monica account linked"
    assert "login e-mail" in reasons["carol"]
    assert reasons["dave"] == "incomplete connection"


def test_values_with_control_characters_and_bad_emails_are_refused():
    bad = {**CD, "password": "pw\nstatus_path = x"}
    plan = cs.build_plan({"alice": bad, "bob": CD}, {"alice": MO, "bob": {"token": "t", "dav_email": "a/b@c"}},
                         resolver=BOOK)
    assert plan["pairs"] == [] and len(plan["skipped"]) == 2


def test_unresolved_address_book_is_skipped_with_a_reason_that_holds_no_secret():
    plan = cs.build_plan({"alice": CD}, {"alice": MO}, resolver=lambda *a: ("", "dav.example: address refused"))
    assert plan["skipped"] == [{"owner": "alice", "reason": "dav.example: address refused"}]
    assert "pw-alice" not in str(plan["skipped"])


def test_nextcloud_flavor_is_the_fallback_only(monkeypatch):
    monkeypatch.setattr(cs.dav, "resolve", lambda *a: (None, "no service"))
    assert cs.resolve_book("https://nc.example/", "alice", "p", "", "nextcloud") == (
        "https://nc.example/remote.php/dav/addressbooks/users/alice/contacts/", "")
    assert cs.resolve_book("https://nc.example/", "alice", "p", "", "") == ("", "no service")
