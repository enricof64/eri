# SPDX-License-Identifier: AGPL-3.0-only
"""Unit tests for brain_core.scopes.labels — no network, no database.

    cd packages && python -m pytest brain_core/scopes/test_labels.py -q

Each test pins one row of the 2026-10-11 multi-user audit: the default that
used to share data with everybody, and the explicit opt-in that still can.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))

from brain_core.scopes.labels import (  # noqa: E402
    QUARANTINE,
    calendar_collection_key,
    calendar_label,
    collection_is_shared,
    nc_folder_rules_apply,
    notebook_owner,
    paperless_owner,
    parse_list,
    parse_user_map,
    shared_calendar_borrowed,
    visible_notebook,
    wealthfolio_target,
)


def test_parse_list():
    assert parse_list(" Famiglia, personal;;X ") == {"famiglia", "personal", "x"}
    assert parse_list("") == frozenset()
    assert parse_list(None) == frozenset()


def test_parse_user_map_and_ambiguity():
    m = parse_user_map("alice=admin,Alice;bob=bob")
    assert m == {"admin": "alice", "alice": "alice", "bob": "bob"}
    # a Paperless account claimed by two brain users routes nowhere
    assert "shared" not in parse_user_map("alice=shared;bob=shared")


# ── calendar ────────────────────────────────────────────────────────────────

HREF = "/remote.php/dav/calendars/admin/famiglia-rossi/"


def test_collection_key_decodes_double_encoding():
    assert calendar_collection_key("/dav/calendars/admin/Famiglia%2520Rossi/") == "famiglia rossi"
    assert calendar_collection_key(HREF) == "famiglia-rossi"


def test_collection_shared_by_name_or_href():
    assert collection_is_shared(HREF, "Famiglia", ["famiglia"])
    assert collection_is_shared(HREF, "Whatever", ["FAMIGLIA-ROSSI"])
    assert not collection_is_shared(HREF, "Personal", ["work"])
    assert not collection_is_shared(HREF, "Famiglia", [])


def test_calendar_default_is_owner_not_family():
    """Finding 9: with no allowlist every collection of the admin account is his."""
    kw = dict(primary_owner="alice", shared_scope="family", allowlist=frozenset())
    assert calendar_label("alice", HREF, "Famiglia", **kw) == "alice"


def test_calendar_allowlisted_collection_is_family():
    kw = dict(primary_owner="alice", shared_scope="family", allowlist={"famiglia"})
    assert calendar_label("alice", HREF, "Famiglia", **kw) == "family"
    assert calendar_label("alice", "/x/personal/", "Personal", **kw) == "alice"


def test_calendar_allowlist_only_for_primary_account():
    """Bob naming a calendar «Famiglia» does not publish it: the allowlist is
    the admin's opt-in for the legacy account, not a name anyone can match."""
    kw = dict(primary_owner="alice", shared_scope="family", allowlist={"famiglia"})
    assert calendar_label("bob", HREF, "Famiglia", **kw) == "bob"


def test_calendar_allowlist_ignored_when_shared_scope_has_own_calendar():
    kw = dict(primary_owner="alice", shared_scope="family", allowlist={"famiglia"},
              shared_has_own=True)
    assert calendar_label("alice", HREF, "Famiglia", **kw) == "alice"


def test_shared_calendar_borrowed():
    assert shared_calendar_borrowed("family", shared_scope="family",
                                    allowlist={"famiglia"}, shared_has_own=False)
    assert not shared_calendar_borrowed("family", shared_scope="family",
                                        allowlist=set(), shared_has_own=False)
    assert not shared_calendar_borrowed("family", shared_scope="family",
                                        allowlist={"famiglia"}, shared_has_own=True)
    assert not shared_calendar_borrowed("bob", shared_scope="family",
                                        allowlist={"famiglia"}, shared_has_own=False)


# ── SiYuan ──────────────────────────────────────────────────────────────────

MAP = {"nb-casa": "family", "nb-helper": "helper"}


def test_unmapped_notebook_belongs_to_owner():
    """Finding 13: a new notebook is private to the primary user, not family."""
    assert notebook_owner("nb-new", MAP, "alice") == "alice"
    assert notebook_owner("nb-casa", MAP, "alice") == "family"
    assert notebook_owner("", MAP, "alice") == "alice"


def test_visible_notebook_filters_by_readable_scopes():
    """Finding 8: Bob (bob+family) sees family notebooks, never Alice's."""
    bob = ["bob", "family"]
    assert visible_notebook("nb-casa", bob, MAP, "alice") == "family"
    assert visible_notebook("nb-projects", bob, MAP, "alice") is None
    assert visible_notebook("nb-helper", bob, MAP, "alice") is None
    assert visible_notebook("nb-projects", ["alice", "family"], MAP, "alice") == "alice"


# ── Paperless ───────────────────────────────────────────────────────────────

RULES = [("bob", ["bob"]), ("family", ["family", "famiglia"])]
KW = dict(tag_rules=RULES, user_map={"bob.c": "bob"}, token_username="admin",
          token_user="alice", unowned_user="alice")


def test_paperless_tag_overrides_owner():
    assert paperless_owner(["Famiglia"], "bob.c", **KW) == ("family", "tag")


def test_paperless_owner_field_routes():
    """Finding 15: Bob's untagged scan goes to her, not to the primary user."""
    assert paperless_owner([], "bob.c", **KW) == ("bob", "owner")


def test_paperless_token_account_is_primary_user():
    assert paperless_owner(["bolletta"], "admin", **KW) == ("alice", "token-owner")


def test_paperless_unowned_goes_to_configured_user():
    assert paperless_owner([], None, **KW) == ("alice", "unowned")


def test_paperless_unmatched_owner_is_quarantined():
    """Never silently someone else: an unknown Paperless account is held back."""
    assert paperless_owner([], "stranger", **KW) == (QUARANTINE, "unmatched")
    assert paperless_owner([], "stranger", **{**KW, "unmatched_user": "alice"}) == ("alice", "unmatched")


def test_paperless_explicit_map_beats_token_account():
    kw = {**KW, "user_map": {"admin": "family"}}
    assert paperless_owner([], "admin", **kw) == ("family", "owner")


# ── Nextcloud ───────────────────────────────────────────────────────────────

def test_nc_folder_rules_only_on_shared_accounts():
    assert not nc_folder_rules_apply("alice", [], {})
    assert nc_folder_rules_apply("alice", ["alice"], {})
    assert nc_folder_rules_apply("casa", [], {"shared_account": "true"})
    assert not nc_folder_rules_apply("bob", ["alice"], {"shared_account": ""})


# ── Wealthfolio ─────────────────────────────────────────────────────────────

ENV = dict(owner="alice", env_url="http://wf_alice:8088", env_password="pw-env")


def test_wealthfolio_owner_env_fallback():
    assert wealthfolio_target("alice", {}, **ENV) == ("http://wf_alice:8088", "pw-env")


def test_wealthfolio_other_user_never_gets_env_url():
    """Finding 22: a password alone must not log Bob into Alice's instance."""
    assert wealthfolio_target("bob", {"password": "pw-c"}, **ENV) == ("", "")
    assert wealthfolio_target("bob", {"url": "http://wf_bob:8088/", "password": "pw-c"},
                              **ENV) == ("http://wf_bob:8088", "pw-c")
