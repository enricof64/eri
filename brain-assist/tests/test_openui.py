# SPDX-License-Identifier: AGPL-3.0-only
"""`mostra_ui` and on-demand prompt blocks (issue #354).

Fictional user only: `alice`.
"""
import json

import pytest

from conftest import bearer

from assist import openui, orchestrator, prompt_blocks
from assist.artifacts import render
from assist.artifacts.store import store

A = bearer("sbmcp_alice")

GOOD = """root = Card([head, kpis, chart, tbl])
head = CardHeader("Spese di ottobre", "Conto corrente")
kpis = OverviewCardBlock([k1, k2])
k1 = OverviewCardItem("tot", Text("text", "Totale"), MetricIndicatorInline("€ 1.284", "vs settembre", {direction: "down", value: 8}))
k2 = OverviewCardItem("spesa", Text("text", "Spesa"), MetricIndicatorInline("€ 412"))
chart = BarChart(["Casa", "Spesa"], [s1], "grouped", "Categoria", "€")
s1 = Series("Ottobre", [530, 412])
tbl = Table([c1, c2])
c1 = Col("Descrizione", ["Esselunga", "Benzina \\"Q8\\""])
c2 = Col("Importo €", [86.4, 62], "number")"""


@pytest.fixture
def users(fake):
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice")
    store()._conn().execute("DELETE FROM artifacts").connection.commit()
    return fake


def offered(fake, i=-1):
    return [t["function"]["name"] for t in fake.llm_requests[i].get("tools") or []]


# ── prompt blocks ───────────────────────────────────────────────────────────

def test_block_is_stable_and_recognised():
    a, b = prompt_blocks.text("openui-v1"), prompt_blocks.text("openui-v1")
    assert a == b and a.startswith("[Istruzioni openui-v1]\n")
    assert prompt_blocks.is_block(a) and prompt_blocks.block_id(a) == "openui-v1"
    assert not prompt_blocks.is_block(a + " ") and not prompt_blocks.is_block("[Istruzioni x]\nhi")
    assert len(a) < 5000                      # ~1.3k tokens (Qwen): budget of #354 + follow-ups and actions
    with pytest.raises(KeyError):
        prompt_blocks.text("../etc")


def test_every_component_in_the_spec_is_whitelisted():
    spec = prompt_blocks.text("openui-v1")
    for comp in openui.COMPONENTS:
        assert f"\n{comp}(" in spec


# ── validation ──────────────────────────────────────────────────────────────

def test_validate_accepts_the_subset():
    assert openui.validate("```\n" + GOOD + "\n```") == GOOD


@pytest.mark.parametrize("src,msg", [
    ('root = Card([f])\nf = Slider("x")', "unknown component"),
    ('root = Card([b])\nb = Button("ok", @ToAssistant("x"))', "an action is"),
    ('root = Card([t])\nt = TextContent($v)', "no bindings"),
    ('x = Card([])', "root"),
    ('root = TextContent("x")', "Card"),
    ('root = Card([a])', "undefined"),
    ('root = Card([a])\na = Separator()\nb = Separator()', "never used"),
    ('root = Card([a])\na = Callout("info", "x")', "3-3 arguments"),
    ('root = Card([a])\na = CardHeader(title: "x")', "positional"),
    ('root = Card([a]) a = Separator()', "one statement per line"),
    ('root = Card([a])\na = Separator()\na = Separator()', "defined twice"),
])
def test_validate_rejects(src, msg):
    with pytest.raises(openui.Invalid) as e:
        openui.validate(src)
    assert msg in str(e.value)


def test_validate_size_limit():
    big = 'root = Card([t])\nt = TextContent("' + "x" * openui.MAX_CHARS + '")'
    with pytest.raises(openui.Invalid):
        openui.validate(big)


# ── offer: off by default, the tool list unchanged ──────────────────────────

def test_off_by_default_tools_unchanged(client, users, monkeypatch):
    monkeypatch.delenv("OPENUI_ENABLED", raising=False)
    users.llm_reply("ciao")
    assert client.post("/v1/assist", json={"text": "ciao"}, headers=A).status_code == 200
    assert "mostra_ui" not in offered(users)
    assert openui.offer(["a", "mostra_ui"], "chat") == ["a"]


def test_on_offers_it_last_to_chat_clients_only(monkeypatch):
    monkeypatch.setenv("OPENUI_ENABLED", "1")
    assert openui.offer(["a", "artifact"], "chat") == ["a", "artifact", "mostra_ui"]
    monkeypatch.delenv("OPENUI_WHATSAPP", raising=False)
    assert openui.offer(["a"], "whatsapp") == ["a"] and openui.offer(["a"], "assist") == ["a"]


# ── the turn: spec on demand, then the card ─────────────────────────────────

def test_spec_then_card_stored_as_ui_artifact(client, users, monkeypatch):
    monkeypatch.setenv("OPENUI_ENABLED", "1")
    users.llm_reply("", tool_calls=[("mostra_ui", {})])
    users.llm_reply("", tool_calls=[("mostra_ui", {"openui": GOOD, "titolo": "Spese",
                                                   "testo": "Hai speso 1.284 euro, 8% meno di settembre."})])
    users.llm_reply("Ecco il riepilogo.")
    r = client.post("/v1/assist", json={"text": "spese del mese?"}, headers=A)
    assert r.status_code == 200, r.text
    res = r.json()
    assert offered(users, 0)[-1] == "mostra_ui"
    # step 2 read the spec as the tool result, byte for byte
    tool_msgs = [m for m in users.llm_requests[1]["messages"] if m.get("role") == "tool"]
    assert tool_msgs[-1]["content"] == prompt_blocks.text("openui-v1")
    ref = res["artifacts"][0]
    assert ref["type"] == "ui" and ref["title"] == "Spese"
    got = client.get(f"/v1/artifacts/{ref['id']}", headers=A).json()
    assert json.loads(got["content"])["openui"] == GOOD
    page = client.get(f"/v1/artifacts/{ref['id']}/render", params={"version": 1}, headers=A)
    assert page.status_code == 200 and "Hai speso 1.284 euro" in page.text
    assert "connect-src 'none'" in page.headers["content-security-policy"]


def test_invalid_program_goes_back_to_the_model(client, users, monkeypatch):
    monkeypatch.setenv("OPENUI_ENABLED", "1")
    users.llm_reply("", tool_calls=[("mostra_ui", {"openui": 'root = Card([f])\nf = Slider("x")',
                                                   "testo": "x"})])
    users.llm_reply("Non riesco a mostrarlo.")
    res = client.post("/v1/assist", json={"text": "spese?"}, headers=A).json()
    assert not res.get("artifacts")
    tool_msgs = [m for m in users.llm_requests[1]["messages"] if m.get("role") == "tool"]
    assert tool_msgs[-1]["content"].startswith("UI NOT shown: unknown component 'Slider'")


def test_artifact_tool_cannot_write_or_edit_ui():
    from assist.artifacts import spec
    with pytest.raises(spec.ArtifactInvalid):
        spec.normalise_type("ui")
    assert "ui" not in spec.TYPES and "ui" in spec.ALL_TYPES


def test_block_stays_whole_in_the_session_history(client, users, monkeypatch):
    monkeypatch.setenv("OPENUI_ENABLED", "1")
    users.llm_reply("", tool_calls=[("mostra_ui", {})])
    users.llm_reply("Te lo scrivo a parole.")
    sid = client.post("/v1/assist", json={"text": "spese?"}, headers=A).json()["session_id"]
    users.llm_reply("Ok.")
    assert client.post("/v1/assist", json={"text": "grazie", "session_id": sid}, headers=A).status_code == 200
    contents = [m.get("content") for m in users.llm_requests[-1]["messages"] if m.get("role") == "tool"]
    assert prompt_blocks.text("openui-v1") in contents


def test_render_fallback_escapes_text():
    doc, _ = render.document({"type": "ui", "title": "t"},
                             {"type": "ui", "title": "t",
                              "content": json.dumps({"openui": "root = Card([])", "testo": "<b>x</b>"})})
    assert "&lt;b&gt;x&lt;/b&gt;" in doc and "<b>x</b>" not in doc
