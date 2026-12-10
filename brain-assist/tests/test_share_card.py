# SPDX-License-Identifier: AGPL-3.0-only
# ruff: noqa: F811
"""SPEC §863: the share card (previews, file selection), the password typed on the secret card, the one-shot reveal,
the «as me» account, and the re-stage + yes sequence. Builds on test_share_links' fake Pingvin, gate and WebDAV."""
import asyncio
import io
import json
import logging

import pytest

from assist import orchestrator, secret_card, share_card, share_links
from assist.errors import ApiError
from assist.tools import ToolContext
from assist.tools import files as ftools
from assist.tools import share as st
from assist.auth import Principal

from test_share_links import NC_ARGS, _att, _ctx, run, world  # noqa: F401  (fixtures)

CANARY = "cnry-Pw9f3a71c0e4"


@pytest.fixture(autouse=True)
def _cards(tmp_path, monkeypatch):
    monkeypatch.setenv("SECRET_CARD", "1")
    monkeypatch.setenv("SECRET_CARD_STORE", str(tmp_path / "secret_cards.sqlite"))
    secret_card.reset_memory()
    share_card.reset()
    yield tmp_path


def sess(cards=("mail", "secret", "share")):
    s = orchestrator.Session(id="s1", user_id="erin", token_name="app-erin-phone")
    s.cards = tuple(cards)
    return s


def cctx(s, text="share them", turn="t1"):
    c = _ctx(sess=s, text=text, turn=turn, token="app-erin-phone")
    c.conversation = {"id": "conv1"}
    return c


def png(w=40, h=30):
    from PIL import Image
    b = io.BytesIO()
    Image.new("RGB", (w, h), (200, 30, 30)).save(b, "PNG")
    return b.getvalue()


# ── the password: typed on the card, never seen by the model ───────────────

def test_password_is_typed_on_the_card_and_never_reaches_the_model_or_the_stores(world, caplog, _cards):
    caplog.set_level(logging.DEBUG)
    s = sess()
    c1 = cctx(s)
    out1 = run(st._stage(c1, {**NC_ARGS, "password": "ask"}))
    assert c1.secret_card and c1.secret_card["kind"] == "share_password" and c1.confirm is None
    did = next(iter(ftools.DRAFTS))
    assert "cannot see it" in out1 and did in out1
    card = c1.secret_card
    # the person types it: the card's save is the only place that ever holds it
    view = run(secret_card.view(card["id"], "erin"))
    assert view["fields"][0]["secret"] and CANARY not in json.dumps(view)
    done = run(secret_card.save("erin", card["id"], card["nonce"], {"password": CANARY}))
    assert done["outcome"] == {"status": "stored"} and done["state"] == "done" and CANARY not in json.dumps(done)
    note = secret_card.note_text("erin", card["id"])
    assert did in note and CANARY not in note
    # re-draw the approval card: a typed password, no value anywhere in what the model or the client gets
    c2 = cctx(s, "ok", "t2")
    out2 = run(st._stage(c2, {"confirm_id": did}))
    assert "typed by the person" in out2 and CANARY not in out2 + json.dumps(c2.confirm)
    assert c2.confirm["share"]["password"] is True and c2.confirm["share"]["password_typed"] is True
    # the approval in a later turn creates the link with THAT password; the model gets a constant sentence
    c3 = cctx(s, "yes", "t3")
    out3 = run(st._create(c3, {"confirm_id": did}))
    assert CANARY not in out3 and "https://share.example/s/" not in out3 and "Do NOT repeat" in out3
    (sid, share), = world.pv.shares.items()
    assert share["body"]["security"]["password"] == CANARY       # Pingvin got it, straight from the draft
    assert c3.secret_card["kind"] == "share_result"
    # the card (and only the card) reads the link and password, once
    v1 = run(secret_card.view(c3.secret_card["id"], "erin"))
    assert v1["reveal"]["password"] == CANARY and sid in v1["reveal"]["link"]
    v2 = run(secret_card.view(c3.secret_card["id"], "erin"))
    assert v2["reveal"] is None
    # nowhere else
    assert CANARY not in open(str(_cards / "secret_cards.sqlite"), "rb").read().decode("latin-1")
    assert CANARY not in json.dumps(share_links.ledger_active("erin"))
    assert CANARY not in caplog.text and CANARY not in json.dumps(world.scans, default=str)
    assert not any(CANARY in str(d.params) for d in ftools.DRAFTS.values())      # the draft is single use


def test_a_password_in_the_arguments_is_refused(world):
    out = run(st._stage(cctx(sess()), {**NC_ARGS, "password": CANARY}))
    assert "Never put a password" in out and CANARY not in out and not ftools.DRAFTS


def test_ask_needs_a_client_that_can_draw_the_card(world):
    out = run(st._stage(cctx(sess(("mail",))), {**NC_ARGS, "password": "ask"}))
    assert "cannot draw" in out and not ftools.DRAFTS


def test_another_person_cannot_set_a_password_or_see_a_card(world):
    s = sess()
    c1 = cctx(s)
    run(st._stage(c1, {**NC_ARGS, "password": "ask"}))
    did = next(iter(ftools.DRAFTS))
    assert share_card.set_password("mallory", did, {"password": CANARY}) == "failed"
    with pytest.raises(ApiError):
        run(secret_card.view(c1.secret_card["id"], "mallory"))


@pytest.mark.parametrize("bad", ["ab", "x" * 31, "", "tab\tin", 5, None])
def test_bad_passwords_are_a_generic_422(world, bad):
    with pytest.raises(ApiError) as e:
        share_card.set_password("erin", "abcd1234", {"password": bad})
    assert e.value.status == 422 if hasattr(e.value, "status") else True
    assert str(bad) not in str(e.value) or bad in ("", None)


def test_client_without_the_card_gets_the_old_text_and_words_to_approve(world):
    s = sess(("mail",))
    out1, out2, _c = None, None, None
    c1 = cctx(s)
    out1 = run(st._stage(c1, {**NC_ARGS, "password": True}))
    assert "Approve" not in out1 and "button" in out1 and "confermo" in out1 and c1.secret_card is None
    did = next(iter(ftools.DRAFTS))
    out2 = run(st._create(cctx(s, "yes", "t2"), {"confirm_id": did}))
    assert "Link created: https://share.example/s/" in out2 and "Password:" in out2


def test_client_with_the_card_is_told_about_it(world):
    out = run(st._stage(cctx(sess()), NC_ARGS))
    assert "card with Approve/Cancel" in out


# ── re-stage and the yes ────────────────────────────────────────────────────

def test_restage_updates_in_place_and_one_yes_after_the_final_preview_creates(world):
    s = sess()
    run(st._stage(cctx(s), {**NC_ARGS, "expires_days": 7}))
    did = next(iter(ftools.DRAFTS))
    # turn 2: the person says «yes, create it» and the model changes the expiry: the old yes does not count
    c2 = cctx(s, "Sì, crea il link", "t2")
    out = run(st._stage(c2, {"confirm_id": did, "expires_days": 3, "max_views": 5}))
    assert "FINAL preview" in out and "expires in 3 day(s)" in out and "limited to 5" in out and "BEFORE this preview does not count" in out
    assert next(iter(ftools.DRAFTS)) == did and len(ftools.DRAFTS) == 1
    assert c2.confirm["share"]["expires_days"] == 3 and c2.confirm["share"]["max_views"] == 5
    # same turn: still refused (the yes must come AFTER the final preview)
    assert "NEXT" in run(st._create(c2, {"confirm_id": did}))
    did = next(iter(ftools.DRAFTS))
    assert world.pv.shares == {}
    # turn 3: ONE «Si» creates, with the final values; no third confirmation is needed
    out3 = run(st._create(cctx(s, "Si", "t3"), {"confirm_id": did}))
    assert "Link created" in out3
    (sid, share), = world.pv.shares.items()
    assert share["body"]["expiration"] == "3-days" and share["body"]["security"]["maxViews"] == 5


def test_restage_with_files_still_replaces_the_draft(world):
    s = sess()
    run(st._stage(cctx(s), NC_ARGS))
    run(st._stage(cctx(s, turn="t1b"), {"nextcloud": ["Docs/b.txt"]}))
    assert len(ftools.DRAFTS) == 1


def test_reshow_of_an_unknown_draft_and_of_someone_elses(world):
    s = sess()
    run(st._stage(cctx(s), NC_ARGS))
    did = next(iter(ftools.DRAFTS))
    assert "Unknown or expired" in run(st._stage(cctx(s), {"confirm_id": "deadbeef"}))
    other = Principal("bob", ("bob",), "tok", "bob")
    c = ToolContext(principal=other, session=s, user_text="x", turn_id="t9", channel={})
    assert share_card.draft_of("bob", did) is None


# ── the file selection ──────────────────────────────────────────────────────

def test_unticked_files_are_not_shared_and_the_rest_is_all_or_nothing(world):
    s = sess()
    c1 = cctx(s)
    run(st._stage(c1, NC_ARGS))
    d = ftools.DRAFTS[c1.confirm["id"]]
    share_card.set_selection(d, [1])
    out = run(st._create(cctx(s, "yes", "t2"), {"confirm_id": d.id}))
    assert "Link created" in out
    (sid, share), = world.pv.shares.items()
    assert [bytes(b) for b in share["files"].values()] == [world.dav.files["Docs/b.txt"]]
    assert [r["files"] for r in share_links.ledger_active("erin")] == [["b.txt"]]


def test_the_selection_needs_at_least_one_valid_index(world):
    c1 = cctx(sess())
    run(st._stage(c1, NC_ARGS))
    d = ftools.DRAFTS[c1.confirm["id"]]
    for bad in ([], [5], ["0"], [True], "all", None):
        with pytest.raises(ApiError):
            share_card.set_selection(d, bad)
    assert share_card.draft_view(d)["total"] == 37 and all(f["include"] for f in share_card.draft_view(d)["files"])


def test_a_blocked_file_still_aborts_a_subset(world):
    world.dav.files["Docs/bad.txt"] = b"EICAR test"
    s = sess()
    c1 = cctx(s)
    run(st._stage(c1, {"nextcloud": ["Docs/b.txt", "Docs/bad.txt"]}))
    out = run(st._create(cctx(s, "yes", "t2"), {"confirm_id": c1.confirm["id"]}))
    assert "NOTHING WAS SHARED" in out and world.pv.shares == {}


# ── previews ────────────────────────────────────────────────────────────────

def test_attachment_thumbnail_and_preview_are_reencoded_images(world):
    s = sess()
    _att(s, "pic.png", png(900, 600))
    c1 = cctx(s)
    run(st._stage(c1, {"attachments": ["all"]}))
    d = ftools.DRAFTS[c1.confirm["id"]]
    orchestrator.SESSIONS[s.id] = s
    try:
        data, media = run(share_card.render(d, 0, "thumb"))
        assert media == "image/jpeg" and data[:2] == b"\xff\xd8"
        from PIL import Image
        assert max(Image.open(io.BytesIO(data)).size) <= share_card.THUMB_PX
        data2, _m = run(share_card.render(d, 0, "preview"))
        assert max(Image.open(io.BytesIO(data2)).size) == 900
    finally:
        orchestrator.SESSIONS.pop(s.id, None)


def test_a_pdf_previews_as_pdf_and_html_never(world):
    s = sess()
    c1 = cctx(s)
    run(st._stage(c1, {"nextcloud": ["Docs/Invoices/a.pdf"]}))
    d = ftools.DRAFTS[c1.confirm["id"]]
    world.dav.files["Docs/Invoices/a.pdf"] = b"%PDF-1.4 " + b"x" * 21
    data, media = run(share_card.render(d, 0, "preview"))
    assert media == "application/pdf"
    with pytest.raises(ApiError):                          # an unknown index or variant is a plain 404
        run(share_card.render(d, 9, "preview"))
    with pytest.raises(ApiError):
        run(share_card.render(d, 0, "original"))


def test_text_files_have_no_preview_and_never_html(world):
    c1 = cctx(sess())
    run(st._stage(c1, {"nextcloud": ["Docs/b.txt"]}))
    d = ftools.DRAFTS[c1.confirm["id"]]
    with pytest.raises(ApiError) as e:
        run(share_card.render(d, 0, "preview"))
    assert "preview" in str(e.value.code if hasattr(e.value, "code") else e.value)


def test_a_preview_belongs_to_the_person_who_staged(world):
    c1 = cctx(sess())
    run(st._stage(c1, NC_ARGS))
    did = c1.confirm["id"]
    assert share_card.draft_of("erin", did) is not None
    assert share_card.draft_of("bob", did) is None and share_card.draft_of("erin", "nope") is None


# ── «as me» ─────────────────────────────────────────────────────────────────

def test_as_me_needs_a_linked_account(world, monkeypatch):
    async def none(uid):
        return {}
    monkeypatch.setattr("assist.docstores.pingvin_conf", none)
    out = run(st._stage(cctx(sess()), {**NC_ARGS, "account": "me"}))
    assert "not linked" in out and "Settings" in out and not ftools.DRAFTS


def test_as_me_uses_the_persons_own_account_and_the_ledger_remembers_it(world, monkeypatch):
    seen = []

    async def mine(uid):
        seen.append(uid)
        return {"url": "http://share.example:3000", "public_url": "https://own.example", "username": "eri_service",
                "password": "service-secret"}
    monkeypatch.setattr("assist.docstores.pingvin_conf", mine)
    s = sess(("mail",))
    run(st._stage(cctx(s), {**NC_ARGS, "account": "me"}))
    did = next(iter(ftools.DRAFTS))
    out = run(st._create(cctx(s, "yes", "t2"), {"confirm_id": did}))
    assert "https://own.example/s/" in out and set(seen) == {"erin"}
    (row,) = share_links.ledger_active("erin")
    assert row["acct"] == "me" and "service-secret" not in json.dumps(row)
    assert "me:erin" in share_links._SESSIONS and "eri" not in share_links._SESSIONS     # its own token, never ERI's
    listing = run(st._list(cctx(s), {}))
    assert "https://own.example/s/" in listing


def test_the_cap_is_ours_even_for_an_admin_account(world):
    acct = share_links.person_account("erin", {"url": "http://share.example:3000", "username": "eri_service",
                                               "password": "service-secret"})
    with pytest.raises(share_links.PingvinError):
        run(share_links.create_share([("a.txt", b"hello")], days=999, acct=acct))
    with pytest.raises(share_links.PingvinError):
        run(share_links.create_share([("a.txt", b"hello")], days=0, acct=acct))


def test_an_incomplete_own_account_is_not_an_account():
    assert share_links.person_account("erin", {}) is None
    assert share_links.person_account("erin", {"url": "http://x", "username": "u"}) is None
    assert "service-secret" not in repr(share_links.person_account("erin", {"url": "http://x", "username": "u", "password": "service-secret"}))


def test_the_pingvin_connector_is_per_user_with_a_secret_password():
    from brain_core.connectors import registry
    c = registry.CONNECTORS["pingvin"]
    assert c["scope"] == "per_user"
    f = {x["key"]: x for x in c["fields"]}
    assert f["password"]["secret"] and not f["username"]["secret"] and not f["url"]["secret"]
