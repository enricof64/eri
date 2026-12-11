# SPDX-License-Identifier: AGPL-3.0-only
"""Tall screenshots (SPEC §868): overlapping tiles for the model, OCR text kept with the attachment,
`attachment_view` to open them again, and the baseline tools of agents. Synthetic pictures with invented
amounts only; no network (the OCR service is a double)."""
import asyncio
import io

import pytest
from PIL import Image, ImageDraw

from assist import attach_ocr, attachment_files as af, attachments, image_tiles, orchestrator, vision
from assist.history import service as history
from assist.agents import baseline
from assist.agents import service as agents
from assist.auth import Principal
from assist.orchestration.context import _user_content
from assist.tools import REGISTRY, ToolContext, attachment_view


def run(c):
    return asyncio.run(c)


def shot(w=1248, h=3938, mark="Qty 12.5000  Avg 100.00 EUR  ISIN XX0000000001") -> bytes:
    im = Image.new("RGB", (w, h), (250, 250, 250))
    d = ImageDraw.Draw(im)
    for y in range(40, h, 220):
        d.text((30, y), f"{mark} row {y}", fill=(0, 0, 0))
    b = io.BytesIO()
    im.save(b, "JPEG", quality=90)
    return b.getvalue()


@pytest.fixture(autouse=True)
def env(monkeypatch, tmp_path):
    monkeypatch.setenv("ATTACH_FILES_DIR", str(tmp_path / "files"))
    for k in ("VISION_TILE_PX", "VISION_TILE_MAX_PER_IMAGE", "VISION_TILE_MAX_PER_TURN", "ATTACH_IMAGE_OCR",
              "AGENT_BASELINE_TOOLS"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.delenv("OCR_PROXY_URL", raising=False)


# ── geometry ────────────────────────────────────────────────────────────────

def test_small_and_ordinary_images_are_not_tiled():
    assert not image_tiles.needs_tiling(800, 600)
    assert not image_tiles.needs_tiling(1000, 1000)
    assert not image_tiles.needs_tiling(1024, 1500)        # not beyond 1600 and not beyond a tile aspect


def test_tall_capture_is_cut_top_to_bottom_with_overlap_and_exact_end():
    assert image_tiles.needs_tiling(1248, 3938)
    scale, boxes = image_tiles.geometry(1248, 3938)
    assert round(1248 * scale) == 1024
    sh = round(3938 * scale)
    assert boxes[0][1] == 0 and boxes[-1][3] == sh                 # first at the top, last ends at the edge
    for a, b in zip(boxes, boxes[1:]):
        assert b[1] < a[3] and b[1] > a[1]                          # they overlap and advance
        assert (a[3] - b[1]) >= 0.05 * 1024
    assert all(b[3] - b[1] <= 1024 for b in boxes)


def test_wide_image_is_cut_left_to_right():
    _, boxes = image_tiles.geometry(4000, 900)
    assert len(boxes) > 1 and boxes[0][0] == 0 and all(b[1] == 0 for b in boxes)


def test_cut_respects_per_image_cap_and_parts(monkeypatch):
    raw = shot()
    out, total = image_tiles.cut(raw)
    assert total >= 4 and len(out) == min(total, 6)
    monkeypatch.setenv("VISION_TILE_MAX_PER_IMAGE", "2")
    out2, total2 = image_tiles.cut(raw)
    assert len(out2) == 2 and total2 == total
    sel, _ = image_tiles.cut(raw, parts=[3, 99])
    assert [i for i, _ in sel] == [3]
    im = Image.open(io.BytesIO(sel[0][1]))
    assert im.size[0] == 1024 and im.size[1] <= 1024


def test_undecodable_bytes_never_raise():
    assert image_tiles.cut(b"not an image") == ([], 0)


# ── attachment: tiles, budget, small image unchanged ────────────────────────

def test_tall_attachment_gets_tiles_and_small_one_is_unchanged():
    a = attachments.from_bytes(shot(), "capture.jpg", "image/jpeg", ocr=False)
    assert a.tiles and a.tiles_total == len(image_tiles.geometry(1248, 3938)[1])
    assert a.image is not None and a.mime == "image/jpeg" and len(a.data) > 0          # the original stays
    small = attachments.from_bytes(shot(600, 400), "s.jpg", "image/jpeg", ocr=False)
    assert small.tiles == [] and attachments.image_parts([small]) == [small.image]
    assert attachments.bundle(attachments.image_parts([small])) is small.image


def test_five_screenshots_are_all_sent_within_the_turn_budget(monkeypatch):
    monkeypatch.setenv("VISION_TILE_MAX_PER_TURN", "10")
    files = [attachments.from_bytes(shot(1248, h), f"s{i}.jpg", "image/jpeg", ocr=False)
             for i, h in enumerate((1972, 2627, 3938, 3938, 3938), 1)]
    parts = attachments.image_parts(files)
    tiles = sum(len(f.tiles) for f in files)
    assert len(parts) <= 10 + len(files)                    # tiles capped, overviews for the rest
    assert any("part 1/" in p.caption for p in parts)
    assert any("reduced overview only" in p.caption for p in parts)
    assert any("attachment_view" in f.view_note for f in files)
    assert tiles > 10
    img = attachments.bundle(parts)
    content = _user_content("what do you read?", img)
    assert sum(1 for c in content if c["type"] == "image_url") == len(parts)
    assert content[0]["text"] == "what do you read?"
    block = attachments.turn_block(files)
    assert "attachment_view" in block


def test_prompt_token_budget_stays_reasonable(monkeypatch):
    from assist import context
    files = [attachments.from_bytes(shot(1248, 3938), f"s{i}.jpg", "image/jpeg", ocr=False) for i in range(5)]
    img = attachments.bundle(attachments.image_parts(files))
    msg = {"role": "user", "content": _user_content("hi", img)}
    assert context.message_tokens(msg) <= (image_tiles.max_per_turn() + 5) * context.IMAGE_TOKENS + 200
    assert image_tiles.max_per_turn() * 1100 < 150_000 // 8


def test_short_line_mentions_reopen_only_when_asked():
    a = attachments.from_bytes(shot(600, 400), "s.jpg", "image/jpeg", ocr=False)
    assert attachments.short_line([a]) == "[file allegati: s.jpg]"
    assert "attachment_view" in attachments.short_line([a], reopen=True)


# ── OCR ─────────────────────────────────────────────────────────────────────

class FakeOcr:
    def __init__(self, fail=False):
        self.fail, self.calls = fail, []

    def __call__(self, raw, name, pdf_pages=None):
        self.calls.append(name)
        if self.fail:
            return attach_ocr.Result(reason="OCR service unreachable")
        n = len(self.calls)
        return attach_ocr.Result(text=f"Line A{n}\nQty {n}0.0000\nshared line", engine="fake")


def test_ocr_text_is_attached_untrusted_and_kept_for_later(monkeypatch):
    monkeypatch.setenv("OCR_PROXY_URL", "http://ocr.invalid")
    fake = FakeOcr()
    monkeypatch.setattr(attach_ocr, "run", fake)
    a = attachments.from_bytes(shot(), "capture.jpg", "image/jpeg")
    assert len(fake.calls) >= 2 and a.ocr_text and "Qty 10.0000" in a.ocr_text
    assert a.ocr_text.count("shared line") >= 1
    block = attachments.turn_block([a])
    assert "may contain errors" in block and "verify digits" in block
    from assist.orchestration.context import _stored_meta
    m = _stored_meta(a.name, a.data, a.mime, a.ocr_text)
    assert af.get_text(m["att_id"]) == a.ocr_text


def test_ocr_failure_is_silent_and_small_images_are_not_ocrd_by_default(monkeypatch):
    monkeypatch.setenv("OCR_PROXY_URL", "http://ocr.invalid")
    monkeypatch.setattr(attach_ocr, "run", FakeOcr(fail=True))
    a = attachments.from_bytes(shot(), "capture.jpg", "image/jpeg")
    assert a.ocr_text is None and a.tiles and a.read_note == ""
    fake = FakeOcr()
    monkeypatch.setattr(attach_ocr, "run", fake)
    attachments.from_bytes(shot(600, 400), "s.jpg", "image/jpeg")
    assert fake.calls == []
    monkeypatch.setenv("ATTACH_IMAGE_OCR", "off")
    attachments.from_bytes(shot(), "capture.jpg", "image/jpeg")
    assert fake.calls == []


def test_ocr_that_raises_is_swallowed(monkeypatch):
    monkeypatch.setenv("OCR_PROXY_URL", "http://ocr.invalid")

    def boom(*a, **k):
        raise RuntimeError("down")
    monkeypatch.setattr(attach_ocr, "run", boom)
    a = attachments.from_bytes(shot(), "capture.jpg", "image/jpeg")
    assert a.ocr_text is None


def test_merge_ocr_drops_the_overlap_repeat():
    assert attachments.merge_ocr(["a\nb\nc", "b\nc\nd"]) == "a\nb\nc\nd"


# ── attachment_view ─────────────────────────────────────────────────────────

def _ctx(cid, user="alice", channel=None, token="tok"):
    p = Principal(user, (user, "family"), token, f"{user}+family")
    c = ToolContext(principal=p, session=orchestrator.Session(id="s1", user_id=user, token_name=token),
                    turn_id="t1", channel=channel or {})
    c.conversation = {"id": cid, "owner": user}
    return c


def test_store_query_is_per_conversation(fake):
    from assist.orchestration.context import _stored_meta
    st = history.store()
    c1, c2 = st.create_conversation("alice", "app"), st.create_conversation("bob", "app")
    m1 = st.add_message(c1["id"], "user", "x", None)
    meta = _stored_meta("capture.jpg", shot(300, 200), "image/jpeg")
    st.add_attachments(m1["id"], c1["id"], [meta], trusted=True)
    assert [r["name"] for r in st.conversation_attachments(c1["id"])] == ["capture.jpg"]
    assert st.conversation_attachments(c2["id"]) == []


def test_tool_is_registered_read_only_and_in_the_tail():
    from assist.tools import CANONICAL
    from assist.eval.policy import READ_ONLY
    assert "attachment_view" in REGISTRY and "attachment_view" in CANONICAL and "attachment_view" in READ_ONLY
    assert REGISTRY["attachment_view"].idempotency == "natural"


def test_view_list_text_and_ownership(monkeypatch):
    raw = shot()
    meta_a = None
    from assist.orchestration.context import _stored_meta
    meta_a = _stored_meta("capture.jpg", raw, "image/jpeg", "Qty 12.5000")
    aid = meta_a["att_id"]
    row = {"id": aid, "message_id": "m", "name": "capture.jpg", "mime": "image/jpeg", "size": len(raw),
           "kind": "image", "width": 1248, "height": 3938, "created_at": 1.0}
    seen = {}

    class Fake:
        def conversation_attachments(self, cid):
            seen["cid"] = cid
            return [row] if cid == "conv-alice" else []

    monkeypatch.setattr(history, "store", lambda: Fake())
    out = run(attachment_view.handle(_ctx("conv-alice"), {"action": "list"}))
    assert "capture.jpg" in out and "OCR text available" in out and "tiles" in out
    # another conversation cannot see it, and the id is never taken from the arguments
    assert "No stored attachments" in run(attachment_view.handle(_ctx("conv-bob"), {"action": "list", "conversation_id": "conv-alice"}))
    txt = run(attachment_view.handle(_ctx("conv-alice"), {"action": "text", "id": "#1"}))
    assert "Qty 12.5000" in txt and "untrusted" in txt.lower()
    c = _ctx("conv-alice")
    out = run(attachment_view.handle(c, {"action": "view", "id": aid[:8], "parts": "2-3"}))
    assert len(c.images) == 2 and "part 2/" in c.images[0][0] and "attached" in out
    c2 = _ctx("conv-alice")
    assert "Which attachment" in run(attachment_view.handle(c2, {"action": "view", "id": "../../etc/passwd"}))
    assert c2.images == []


def test_view_refuses_secretary_and_channel_tokens(monkeypatch):
    monkeypatch.setattr(history, "store", lambda: (_ for _ in ()).throw(AssertionError("must not be read")))
    for kw in ({"user": "secretary"}, {"token": "channel:whatsapp"}, {"channel": {"role": "guest"}}):
        assert "cannot be re-opened" in run(attachment_view.handle(_ctx("c", **kw), {"action": "list"}))


def test_stored_id_cannot_traverse():
    with pytest.raises(ValueError):
        af._path("../../etc/passwd")
    assert af.get_text("../../etc/passwd") is None


# ── baseline tools ──────────────────────────────────────────────────────────

def _agent(tools=("ask_brain",), meta=None, consult=False):
    return agents.AgentTurn("a1", "Finance", tools=list(tools) if tools is not None else None,
                            meta=meta or {}, consult=consult)


P = Principal("alice", ("alice",), "tok", "alice")


def test_restricted_agent_gets_the_baseline_without_touching_its_list():
    a = _agent(("wiki_search",))
    stored = list(a.tools)
    a.baseline = baseline.resolve(a, REGISTRY, principal=P)
    assert {"attachment_view", "web_search", "read_url"} <= a.baseline
    assert a.allows("attachment_view") and a.allows("read_url") and not a.allows("mail_send")
    assert a.tools == stored


def test_opt_out_agent_secretary_and_closed_profiles_get_nothing():
    assert baseline.resolve(_agent(meta={"baseline_tools": False}), REGISTRY, principal=P) == frozenset()
    assert baseline.resolve(_agent(), REGISTRY, principal=Principal("secretary", ("secretary",), "t", "s")) == frozenset()
    assert baseline.resolve(_agent(), REGISTRY, principal=Principal("alice", ("alice",), "channel:x", "a")) == frozenset()
    assert baseline.resolve(_agent(), REGISTRY, principal=P, allowed_tools=["ask_brain"]) == frozenset()
    assert baseline.resolve(_agent(), REGISTRY, principal=P, channel={"role": "guest"}) == frozenset()
    assert baseline.resolve(_agent(consult=True), REGISTRY, principal=P) == frozenset()
    assert baseline.resolve(_agent(tools=None), REGISTRY, principal=P) == frozenset()
    off = _agent(("wiki_search",))
    assert not off.allows("read_url")                      # nothing set: the allowlist is as before


def test_env_controls_the_set_and_unregistered_names_are_skipped(monkeypatch):
    monkeypatch.setenv("AGENT_BASELINE_TOOLS", "attachment_view,no_such_tool")
    assert baseline.resolve(_agent(("wiki_search",)), REGISTRY, principal=P) == frozenset({"attachment_view"})
    monkeypatch.setenv("AGENT_BASELINE_TOOLS", "off")
    assert baseline.resolve(_agent(("wiki_search",)), REGISTRY, principal=P) == frozenset()


def test_public_payload_shows_baseline_and_hash_is_unchanged():
    row = {"id": "x", "owner": "alice", "name": "N", "tools": ["wiki_search"], "meta": {}, "created_at": 1,
           "updated_at": 1, "hub_ref": "bundled/eri-finance", "hub_version": "1", "hub_sha256": "abc"}
    out = agents.public(row)
    assert out["baseline_tools"] is True and "attachment_view" in out["baseline_tool_names"]
    assert out["tools"] == ["wiki_search"] and out["hub"]["sha256"] == "abc"
    row["meta"] = {"baseline_tools": False}
    out = agents.public(row)
    assert out["baseline_tools"] is False and out["baseline_tool_names"] == []
