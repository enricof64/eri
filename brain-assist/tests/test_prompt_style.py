# SPDX-License-Identifier: MPL-2.0
"""SPEC §114: the system prompt follows the client and the configuration.

* the reply style is a constant per client kind (voice by default, Markdown
  for text chat clients), byte-identical between calls;
* phone rules only when phone tools are offered;
* «What you can do here» and the tool notes come from the tools actually
  offered (each tool carries its line), the MCP servers offered and the
  connectors feeding the Brain: switching one on or off adds or removes its
  line, the same configuration gives the same bytes;
* the persona is cut at a sentence/word boundary and comes LAST.
Fictional people only (alice)."""
import asyncio

import httpx

from assist import brain, prompt, skills, tools
from assist.agents import service as agents
from assist.auth import Principal
from assist.tools import ServerTool

ALICE = Principal(user_id="alice", scopes=("alice",), token_name="t", declared_scope="alice",
                  display_name="Alice")


def run(coro):
    return asyncio.run(coro)


def _sp(**kw):
    return run(prompt.system_prompt(ALICE, **kw))


# ── style per client ──────────────────────────────────────────────────────────

def test_voice_style_by_default_and_chat_style_for_chat_clients(fake):
    voice = _sp()
    assert prompt.STYLE_VOICE in voice and prompt.STYLE_CHAT not in voice
    chat = _sp(client="chat")
    assert prompt.STYLE_CHAT in chat and prompt.STYLE_VOICE not in chat
    assert _sp(client="chat") == chat and _sp() == voice
    assert prompt.STYLE_VOICE in _sp(client="assist")


def test_chat_style_clients_are_configurable(fake, monkeypatch):
    monkeypatch.setenv("CHAT_STYLE_CLIENTS", "chat,app")
    assert prompt.STYLE_CHAT in _sp(client="app")


def test_phone_rules_only_with_phone_tools(fake):
    assert prompt.PHONE_RULES not in _sp(client="chat")
    assert "`call`" not in _sp(client="chat")
    with_phone = _sp(device=["set_alarm"])
    assert prompt.PHONE_RULES in with_phone and prompt.CALL_RULE not in with_phone
    assert prompt.CALL_RULE in _sp(device=["set_alarm", "call"])


def test_language_rule_and_confirmations(fake):
    text = _sp()
    assert prompt.LANGUAGE in text
    assert "«Big requests» below" not in text
    clar = _sp(clarify=True, client="chat")
    assert "«Big requests» below" in clar and prompt.CLARIFY_RULE in clar


# ── abilities from what is offered ────────────────────────────────────────────

def test_abilities_follow_the_offered_tools_in_a_fixed_order(fake):
    names = ["weather", "ask_brain", "task_list"]
    a = prompt.abilities_block(names)
    assert a == prompt.abilities_block(list(reversed(names)))
    assert a.index(tools.REGISTRY["ask_brain"].ability) < a.index(tools.REGISTRY["weather"].ability)
    assert tools.REGISTRY["ask_brain"].hint in a
    assert tools.HERE_HINT in a
    without = prompt.abilities_block(["ask_brain", "task_list"])
    assert tools.REGISTRY["weather"].ability not in without and tools.HERE_HINT not in without


def test_shared_hint_is_listed_once(fake):
    a = prompt.abilities_block(["weather", "location", "nearby_places"])
    assert a.count(tools.HERE_HINT) == 1


def test_every_canonical_area_has_a_line(fake):
    # the tools that open an area carry a line next to their definition
    for n in ("ask_brain", "task_list", "calendar_list", "web_search", "deep_research",
              "delegate_task", "piano_lavoro", "cerca_wiki", "percorso", "github_repo",
              "mail_search", "paperless_upload", "nextcloud_upload"):
        if n in tools.REGISTRY:
            assert tools.REGISTRY[n].ability, n


def test_background_task_status_is_offered_with_delegate_task():
    i = tools.CANONICAL.index("delegate_task")
    assert tools.CANONICAL[i + 1] == "background_task_status"


def _mcp(name, slug):
    async def h(ctx, args):
        return ""
    return ServerTool(f"mcp__{slug}__x", "d", {"type": "object"}, h, ability=f"tools of «{name}»")


def test_mcp_servers_offered_get_one_line_each(fake):
    a = prompt.abilities_block(["ask_brain"], [_mcp("Acme CRM", "acme"), _mcp("Acme CRM", "acme")])
    assert a.count("tools of «Acme CRM»") == 1
    assert "Acme CRM" not in prompt.abilities_block(["ask_brain"])
    assert "Acme CRM" in _sp(mcp=[_mcp("Acme CRM", "acme")], offered=["ask_brain"])


def _integrations(fake, connectors):
    fake.routes["GET mem0/v1/internal/integrations"] = lambda r: httpx.Response(200, json={
        "user_id": "alice", "primary": "alice", "connectors": connectors})


def _conn(key, label, **kw):
    c = {"key": key, "label": label, "icon": "", "scope": "per_user", "category": "files",
         "consumers": ["eri-brain-ingest"], "provided_by": "", "reuses": "", "source": key,
         "row": True, "missing": [], "env": False, "ingest": None}
    c.update(kw)
    return c


def test_brain_sources_follow_the_connector_states(fake):
    _integrations(fake, [_conn("paperless", "Paperless-ngx"), _conn("immich", "Immich"),
                         _conn("monica", "Monica", missing=["token"]),
                         _conn("llm", "Modello", category="ai", consumers=["eri-brain-api"])])
    text = _sp()
    assert "Sources indexed in the Brain (ask_brain): Immich, Paperless-ngx." in text
    assert "Monica" not in text and "Modello" not in text
    assert _sp() == text                                  # cached: byte-identical
    # the person switches Immich off: the line changes with the configuration
    brain.reset_cache()
    _integrations(fake, [_conn("paperless", "Paperless-ngx"), _conn("immich", "Immich", row=False)])
    after = _sp()
    assert "Sources indexed in the Brain (ask_brain): Paperless-ngx." in after
    assert "Immich" not in after
    # a failed last import keeps the source (its data is in the Brain)
    brain.reset_cache()
    _integrations(fake, [_conn("immich", "Immich", ingest={"status": "error", "error": True})])
    assert "(ask_brain): Immich." in _sp()


def test_brain_sources_unreachable_means_no_line_and_no_failure(fake):
    text = _sp()                                          # mem0 answers 404 here
    assert "Sources indexed in the Brain" not in text


def test_no_brain_sources_without_ask_brain(fake):
    _integrations(fake, [_conn("immich", "Immich")])
    assert "Immich" not in _sp(offered=["weather"])


# ── persona: whole words, last ────────────────────────────────────────────────

def test_persona_cut_at_a_boundary():
    long = "Alice ama la montagna. " * 40
    out = prompt.clip_persona(long, 100)
    assert out.endswith(".") and len(out) <= 100
    words = "parola" + " parolalunga" * 100
    out = prompt.clip_persona(words, 100)
    assert out.endswith("…") and "parolalunga…" in out
    assert prompt.clip_persona("breve.") == "breve."


def test_persona_comes_after_the_constant_blocks(fake, monkeypatch, tmp_path):
    monkeypatch.setenv("SKILLS_STORE", str(tmp_path / "skills.sqlite"))

    async def persona(uid):
        return "PERSONA-alice"
    monkeypatch.setattr(brain, "persona", persona)
    text = _sp(clarify=True, client="chat", cite=True, irony=True)
    assert text.rstrip().endswith("PERSONA-alice")
    for block in (prompt.CLARIFY_RULE, prompt.IRONY_RULE):
        assert text.index(block) < text.index("PERSONA-alice")


# ── skills and agents ─────────────────────────────────────────────────────────

def test_on_request_skill_descriptions_lose_their_shouting():
    d = skills.listed_description("You MUST use this before any creative work - ALWAYS.")
    assert "MUST" not in d and "must use this" in d and "always" in d
    assert "oblige you to nothing" in skills.HEAD_ASKED


def test_agents_keep_the_output_channels():
    for n in ("piano_lavoro", "mostra_ui", "follow_up"):
        assert n in agents.ALWAYS and n in agents.ALWAYS_USE
