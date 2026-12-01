# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §166: provenance labels in what the model reads, and the review routes of the app."""
import json

import httpx
import pytest

from conftest import bearer
from assist import brain_app
from assist.tools.brain_tools import _fmt_ask, fmt_memories, remember_provenance


@pytest.fixture(autouse=True)
def _reset_sections_cache(fake):
    brain_app.reset_cache()
    yield
    brain_app.reset_cache()


def _tok(fake, scope="erin+family", allowed=("erin", "family")):
    fake.add_token("sbmcp_e", scope, list(allowed))
    return bearer("sbmcp_e")


def test_prefetch_lines_carry_the_provenance_label():
    mems = [{"memory": "La cauzione è di 1.800 €", "_user": "erin", "metadata": {"valid_from": "2026-11-05"},
             "provenance": {"label": "remembered from a chat, unconfirmed"}},
            {"memory": "Erin ama il jazz", "_user": "erin"}]
    out = fmt_memories(mems).splitlines()
    assert out[0] == "- (erin 2026-11-05; remembered from a chat, unconfirmed) La cauzione è di 1.800 €"
    assert out[1] == "- (erin) Erin ama il jazz"


def test_ask_lines_label_memories_only():
    res = [{"layer": "memory", "text": "La cauzione è di 1.800 €", "user_id": "erin",
            "provenance": {"label": 'remembered from a chat; CONFLICTS with document "Contratto" p.4: it says 1.500 €'}},
           {"layer": "document", "text": "deposito cauzionale 1.500 €", "meta": {"title": "Contratto"},
            "provenance": {"label": "ignored"}}]
    out = _fmt_ask(res).splitlines()
    assert 'CONFLICTS with document "Contratto" p.4' in out[0]
    assert "ignored" not in out[1]


@pytest.mark.parametrize("fact,user,said_by", [
    ("Erin ama il jazz", "ricordati che amo il jazz", "person"),
    ("La cauzione è di 1.800 €", "ricorda: la cauzione è 1.800 euro", "person"),
    ("La cauzione è di 1.800 €", "ricordati la cauzione del contratto", "assistant"),
])
def test_remember_says_who_wrote_the_numbers(fact, user, said_by):
    p = remember_provenance(fact, user, "c1")
    assert p == {"kind": "conversation", "via": "remember", "conversation_id": "c1", "said_by": said_by}


def _mem(fake, owner):
    fake.routes["GET mem0/v1/memories/m1"] = lambda r: httpx.Response(
        200, json={"id": "m1", "memory": "x", "user_id": owner, "metadata": {}})
    seen = []

    def act(r):
        seen.append(r)
        return httpx.Response(200, json={"status": "ok", "id": "m1"})
    for k in ("PATCH mem0/v1/memories/m1", "POST mem0/v1/memories/m1/confirm",
              "POST mem0/v1/memories/m1/use-document"):
        fake.routes[k] = act
    return seen


def test_confirm_and_use_document_forwarded_in_scope(client, fake):
    h = _tok(fake)
    seen = _mem(fake, "family")
    assert client.post("/v1/app/memories/m1/confirm", headers=h).status_code == 200
    assert client.post("/v1/app/memories/m1/use-document", headers=h, json={"doc_id": "d1"}).status_code == 200
    assert json.loads(seen[1].content) == {"doc_id": "d1"}
    assert client.patch("/v1/app/memories/m1", headers=h, json={"text": "nuovo", "confirm": True}).status_code == 200
    assert json.loads(seen[2].content) == {"memory": "nuovo", "confirm": True}


def test_review_actions_out_of_scope_are_404_and_not_forwarded(client, fake):
    h = _tok(fake)
    seen = _mem(fake, "cleo")
    assert client.post("/v1/app/memories/m1/confirm", headers=h).status_code == 404
    assert client.post("/v1/app/memories/m1/use-document", headers=h, json={}).status_code == 404
    assert seen == []


def test_review_and_about_lists(client, fake):
    h = _tok(fake)
    got = []

    def review(r):
        got.append(dict(r.url.params))
        return httpx.Response(200, json={"results": [{"id": "m1", "memory": "x", "provenance": {"kind": "conversation"}}],
                                         "counts": {"conflicts": 0, "unconfirmed": 1}})

    def about(r):
        got.append(json.loads(r.content))
        return httpx.Response(200, json={"results": [], "documents": [{"doc_id": "d1"}]})
    fake.routes["GET mem0/v1/memories/review"] = review
    fake.routes["POST mem0/v1/memories/about"] = about
    r = client.get("/v1/app/memory-review", headers=h)
    assert r.status_code == 200 and r.json()["counts"]["unconfirmed"] == 1
    assert got[0]["user_id"] == "erin"
    r = client.get("/v1/app/memory-about?q=cauzione&user_id=family", headers=h)
    assert r.status_code == 200 and r.json()["documents"] == [{"doc_id": "d1"}]
    assert got[1] == {"query": "cauzione", "user_id": "family", "limit": 20, "check": True}
    assert client.get("/v1/app/memory-review?user_id=cleo", headers=h).status_code in (403, 404)


# ── SPEC §727: a memory from a document nobody confirmed is not a fact about the person ──
QUIZ = {"memory": "Prefers to walk barefoot", "_user": "erin",
        "provenance": {"kind": "document", "title": "Lifestyle quiz", "status": "unconfirmed",
                       "label": 'from document "Lifestyle quiz", not confirmed'}}


def test_unconfirmed_document_preference_is_marked_do_not_assert():
    line = fmt_memories([QUIZ])
    assert 'from document "Lifestyle quiz", not confirmed' in line
    assert "unverified, do not assert" in line


def test_label_gets_not_confirmed_even_if_the_api_label_lacks_it():
    m = dict(QUIZ, provenance={"kind": "document", "label": 'from document "Lifestyle quiz"'})
    assert "not confirmed" in fmt_memories([m])


def test_confirmed_or_stated_memories_are_not_marked():
    ok = {"memory": "Prefers tea", "_user": "erin",
          "provenance": {"kind": "document", "confirmed_at": "2026-11-01", "label": 'from document "Q", confirmed'}}
    stated = {"memory": "Always walks barefoot", "_user": "erin",
              "provenance": {"kind": "stated", "label": "stated by the person"}}
    out = fmt_memories([ok, stated])
    assert "do not assert" not in out and "not confirmed" not in out


def test_unconfirmed_non_preference_is_not_marked_as_assert_risk():
    m = dict(QUIZ, memory="The quiz has 12 questions")
    out = fmt_memories([m])
    assert "not confirmed" in out and "do not assert" not in out


def test_ask_lines_mark_the_same_way():
    res = [{"layer": "memory", "text": "Never wears shoes", "user_id": "erin", "provenance": QUIZ["provenance"]}]
    assert "do not assert" in _fmt_ask(res)


def test_prompt_has_the_source_and_no_self_blame_rules():
    from assist import prompt
    r = prompt.RULES
    assert "I know that you prefer" in r and "never claim it was your own mistake" in r
    assert "no tool to edit or delete memories" in r


def test_followup_context_keeps_source_so_the_model_can_answer_with_it():
    # turn 2 «in what sense?»: the prefetch block still carries the source and the rule
    block = fmt_memories([QUIZ])
    assert "Lifestyle quiz" in block and "not confirmed" in block


def test_prefetch_drops_unverified_preferences_but_keeps_plain_facts():
    from assist.tools.brain_tools import prefetch_safe
    plain = dict(QUIZ, memory="The quiz has 12 questions")
    scen = {"memory": "Always prefers silence", "provenance": {"kind": "scenario"}}
    conf = {"memory": "Prefers tea", "provenance": {"kind": "document", "confirmed_at": "2026-11-01"}}
    assert prefetch_safe([QUIZ, plain, scen, conf]) == [plain, conf]


def test_prefetch_header_does_not_give_documents_authority_over_the_person():
    import inspect
    from assist.orchestration import turn
    src = inspect.getsource(turn)
    assert "never on facts or preferences of the person" in src
