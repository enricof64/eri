# SPDX-License-Identifier: AGPL-3.0-only
"""busy_offer.py: the card, the answer resolution and who may be offered the API model."""
from assist import busy_offer as bo


def _answer(label):
    return {"ask_id": bo.PREFIX + "abc", "answers": [{"title": bo.TITLE, "selected": [label], "other": ""}]}


HIST = [{"role": "user", "content": "prima domanda"}, {"role": "assistant", "content": "ok"},
        {"role": "user", "content": [{"type": "text", "text": "domanda originale"}]}]


def test_card_has_two_closed_options_and_a_busy_id():
    c = bo.card('alice')
    assert c["id"].startswith(bo.PREFIX)
    q = c["questions"][0]
    assert [o["label"] for o in q["options"]] == [bo.LABEL_API, bo.LABEL_WAIT]
    assert q["allow_other"] is False


def test_resolve_api_returns_original_question():
    assert bo.resolve(_answer(bo.LABEL_API), HIST) == ("domanda originale", True)


def test_resolve_wait_and_cancel_do_not_use_the_api():
    assert bo.resolve(_answer(bo.LABEL_WAIT), HIST) == ("domanda originale", False)
    a = _answer(bo.LABEL_API)
    a["cancelled"] = True
    assert bo.resolve(a, HIST)[1] is False


def test_resolve_without_history_has_no_question():
    assert bo.resolve(_answer(bo.LABEL_API), [])[0] is None


def test_is_answer_only_for_busy_cards():
    assert bo.is_answer(_answer(bo.LABEL_API))
    assert not bo.is_answer({"ask_id": "ask_123"}) and not bo.is_answer(None)


def test_off_without_a_configured_model(monkeypatch):
    monkeypatch.delenv("BUSY_FALLBACK_MODEL", raising=False)
    assert bo.eligible("alice", "alice", True, "qwen") is False


def test_off_for_clients_without_cards_or_when_already_on_the_fallback(monkeypatch):
    monkeypatch.setenv("BUSY_FALLBACK_MODEL", "deepseek")
    assert bo.eligible("alice", "alice", False, "qwen") is False
    assert bo.eligible("alice", "alice", True, "deepseek") is False


def test_claim_is_once_per_person_and_only_for_issued_cards():
    cid = bo.card("alice")["id"]
    assert bo.claim(cid, "bob") is False          # another person's card
    cid = bo.card("alice")["id"]
    assert bo.claim(cid, "alice") is True
    assert bo.claim(cid, "alice") is False        # spent
    assert bo.claim("ask_busy_madeup", "alice") is False
