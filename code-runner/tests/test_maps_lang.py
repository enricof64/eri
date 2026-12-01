# SPDX-License-Identifier: AGPL-3.0-only
"""The language check of a code map (SPEC §181 decision 9): the English
detector, the translation batches (JSON in/out, ids kept, bad replies
refused), and the fix of a map folder (graph.json, index.html, the
descriptions and architecture.json a refresh reads again)."""
import json
import os

import pytest

from code_runner import maps_lang as L


@pytest.mark.parametrize("text,target,english", [
    ("Reads the settings and returns the list of models.", "it", True),
    ("Login with GitHub", "it", True),
    ("Legge le impostazioni e restituisce l'elenco dei modelli.", "it", False),
    ("Il programma", "it", False),
    ("Controlla che funzioni", "it", False),
    ("Health check endpoint", "it", False),                   # no function word: not decided English
    ("Avvia il server MCP with cache", "it", False),          # one English word in Italian text
    ("Liest die Einstellungen und gibt also die Liste zurück.", "de", False),   # «also» is German too
    ("Reads the settings for the app.", "de", True),
    ("On lit les réglages pour le serveur.", "fr", False),    # «on» is French too
    ("Lee la configuración y devuelve la lista.", "es", False),
    ("Loads the config.", "es", True),
    ("", "it", False),
])
def test_looks_english(text, target, english):
    assert L.looks_english(text, target) is english


def test_english_share_counts_only_written_texts():
    assert L.english_share(["Reads the file.", "", "Legge il file.", None], "it") == (1, 2)


GRAPH = {"project": {"name": "Acme", "summary": "The app of the shop."},
         "files": [{"p": "a.py", "name": "Entry", "d": "Starts the server."},
                   {"p": "b.py", "name": "Dati", "d": "Legge i dati."}, {"p": "c.py", "d": ""}],
         "routes": [{"f": "a.py", "m": "GET", "p": "/x", "name": "List", "d": "Returns the list."}],
         "nodes": [{"id": "core", "label": "Core", "summary": "The core."}],
         "flows": [{"id": "ask", "title": "Ask", "description": "How a question goes.",
                    "steps": [{"ref": "n:core", "note": "The core answers."}]}],
         "tour": [{"ref": "n:core", "title": "Start", "note": "Start here."}]}


def test_entries_and_apply_round_trip_by_stable_ids():
    e = L.entries(GRAPH)
    assert set(e) == {"p", "f:a.py", "f:b.py", "r:a.py|GET /x", "n:core", "fl:ask", "fs:ask:0", "t:0"}
    assert e["f:a.py"] == {"name": "Entry", "d": "Starts the server."} and "f:c.py" not in e
    g = json.loads(json.dumps(GRAPH))
    L.apply(g, {"f:a.py": {"d": "Avvia il server."}, "r:a.py|GET /x": {"name": "Elenco", "d": ""},
                "fs:ask:0": {"note": "Risponde il nucleo."}, "t:0": {"title": "Inizio"}})
    assert g["files"][0] == {"p": "a.py", "name": "Entry", "d": "Avvia il server."}
    assert g["routes"][0]["name"] == "Elenco" and g["routes"][0]["d"] == "Returns the list."   # empty never wins
    assert g["flows"][0]["steps"][0]["note"] == "Risponde il nucleo." and g["tour"][0]["title"] == "Inizio"


def test_parse_reply_needs_the_same_ids_and_fields():
    batch = {"f:a.py": {"name": "Entry", "d": "Starts."}}
    assert L.parse_reply('```json\n{"f:a.py": {"name": "Ingresso", "d": "Avvia."}}\n```', batch)
    assert L.parse_reply('{"f:a.py": {"name": "Ingresso"}}', batch) is None             # a field lost
    assert L.parse_reply('{"f:b.py": {"name": "x", "d": "y"}}', batch) is None          # another id
    assert L.parse_reply('{"f:a.py": {"name": 1, "d": "y"}}', batch) is None
    assert L.parse_reply("not json", batch) is None


def test_translate_batches_retries_and_leaves_a_failed_batch_alone():
    todo = {f"f:{i}": {"d": f"Text {i}"} for i in range(65)}
    seen = []

    def call(msgs):
        b = json.loads(msgs[-1]["content"])
        seen.append(len(b))
        if "f:30" in b:
            return "garbage"
        return json.dumps({k: {"d": "Testo"} for k in b})
    done, failed = L.translate(todo, "it", call)
    assert seen == [30, 30, 30, 5] and failed == 1                # 3 batches + 1 retry of the bad one
    assert len(done) == 35 and "f:30" not in done


def _folder(tmp_path, graph):
    d = tmp_path / "floorplan"
    (d / "descriptions").mkdir(parents=True)
    (d / "graph.json").write_text(json.dumps(graph))
    (d / "index.html").write_text("<html><script>window.FLOORPLAN = " + json.dumps(graph)
                                  + ";</script><script>go()</script></html>")
    (d / "descriptions" / "core.json").write_text(json.dumps({
        "files": {"a.py": {"name": "Entry", "description": "Starts the server."}},
        "routes": {"GET /x": {"name": "List", "description": "Returns the list."}}}))
    (d / "architecture.json").write_text(json.dumps({"project": {"summary": "The app of the shop."},
                                                     "nodes": [{"id": "core", "label": "Core"}], "tour": []}))
    return str(d)


def _italian(msgs):
    b = json.loads(msgs[-1]["content"])
    return json.dumps({k: {f: f"IT {v[f]} </script>" for f in v} for k, v in b.items()})


def test_fix_language_translates_above_the_threshold_everywhere_a_refresh_reads(tmp_path):
    folder = _folder(tmp_path, GRAPH)
    rep = L.fix_language(folder, "it", _italian)
    assert rep["descriptions"] == 3 and rep["english"] == 2 and rep["translated"] == 7
    g = json.loads(open(os.path.join(folder, "graph.json")).read())
    assert g["files"][0]["d"] == "IT Starts the server. </script>" and g["files"][1]["d"] == "Legge i dati."
    html = open(os.path.join(folder, "index.html")).read()
    assert html.count("</script>") == 2 and "<\\/script>" in html and html.endswith("<script>go()</script></html>")
    desc = json.loads(open(os.path.join(folder, "descriptions", "core.json")).read())
    assert desc["files"]["a.py"]["description"].startswith("IT ")
    assert desc["routes"]["GET /x"]["name"] == "IT List </script>"
    arch = json.loads(open(os.path.join(folder, "architecture.json")).read())
    assert arch["nodes"][0]["label"].startswith("IT ") and arch["project"]["summary"].startswith("IT ")


def test_fix_language_below_the_threshold_or_in_english_calls_nothing(tmp_path):
    def never(msgs):
        raise AssertionError
    clean = json.loads(json.dumps(GRAPH))
    clean["files"] = [{"p": f"{i}.py", "d": "Legge i dati del negozio."} for i in range(19)] + [GRAPH["files"][0]]
    clean["routes"] = []
    rep = L.fix_language(_folder(tmp_path / "a", clean), "it", never)
    assert rep == {"target": "it", "descriptions": 20, "english": 2 - 1, "share": 0.05}
    assert L.fix_language(_folder(tmp_path / "b", GRAPH), "en", never) == {"target": "en"}


def test_check_language():
    assert L.check_language(" DE ") == "de"
    with pytest.raises(ValueError):
        L.check_language("pt-br")
