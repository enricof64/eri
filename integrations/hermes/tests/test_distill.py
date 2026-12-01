# SPDX-License-Identifier: AGPL-3.0-only
import json
from second_brain.distill import Fact, extract_facts, pick_content

MSGS = [
    {"role": "user", "content": "ho comprato una macchina nuova"},
    {"role": "assistant", "content": "bene!"},
]


def test_pick_content_preferisce_content():
    assert pick_content({"content": "a", "reasoning_content": "b"}) == "a"


def test_pick_content_ripiega_su_reasoning_quando_content_e_none():
    assert pick_content({"content": None, "reasoning_content": "b"}) == "b"


def test_pick_content_vuoto_se_entrambi_assenti():
    assert pick_content({"content": None, "reasoning_content": ""}) == ""


def test_estrae_i_fatti_dal_json_del_modello():
    payload = json.dumps([
        {"text": "l'utente ha comprato una macchina", "fact_key": "auto", "category": "personal"}
    ])
    facts = extract_facts(MSGS, lambda prompt: payload)
    assert facts == [Fact(text="l'utente ha comprato una macchina",
                          fact_key="auto", category="personal")]


def test_json_dentro_un_blocco_markdown_viene_estratto():
    payload = "```json\n[{\"text\": \"t\", \"fact_key\": \"k\", \"category\": \"personal\"}]\n```"
    assert len(extract_facts(MSGS, lambda p: payload)) == 1


def test_risposta_vuota_non_produce_fatti():
    assert extract_facts(MSGS, lambda p: "") == []


def test_json_invalido_non_produce_fatti_e_non_solleva():
    assert extract_facts(MSGS, lambda p: "non sono json") == []


def test_fatto_senza_fact_key_viene_scartato():
    payload = json.dumps([{"text": "t", "category": "personal"}])
    assert extract_facts(MSGS, lambda p: payload) == []


def test_rispetta_max_facts():
    payload = json.dumps([
        {"text": "t%d" % i, "fact_key": "k%d" % i, "category": "personal"}
        for i in range(10)
    ])
    assert len(extract_facts(MSGS, lambda p: payload, max_facts=3)) == 3


def test_conversazione_vuota_non_chiama_il_modello():
    chiamate = []

    def complete(prompt):
        chiamate.append(prompt)
        return "[]"

    assert extract_facts([], complete) == []
    assert chiamate == []
