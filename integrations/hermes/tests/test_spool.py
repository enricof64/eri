# SPDX-License-Identifier: AGPL-3.0-only
import json
from second_brain.spool import Spool


def test_append_e_drain_riproduce_in_ordine(tmp_path):
    s = Spool(tmp_path / "spool.jsonl")
    s.append({"n": 1})
    s.append({"n": 2})
    visti = []
    inviati = s.drain(lambda p: visti.append(p))
    assert inviati == 2
    assert [v["n"] for v in visti] == [1, 2]


def test_drain_svuota_il_file(tmp_path):
    p = tmp_path / "spool.jsonl"
    s = Spool(p)
    s.append({"n": 1})
    s.drain(lambda payload: None)
    assert not p.exists() or p.read_text() == ""


def test_drain_conserva_cio_che_fallisce(tmp_path):
    p = tmp_path / "spool.jsonl"
    s = Spool(p)
    s.append({"n": 1})
    s.append({"n": 2})

    def send(payload):
        if payload["n"] == 2:
            raise RuntimeError("ancora giu'")

    inviati = s.drain(send)
    assert inviati == 1
    restanti = [json.loads(l) for l in p.read_text().splitlines() if l.strip()]
    assert [r["n"] for r in restanti] == [2]


def test_tetto_sulle_voci_scarta_le_piu_vecchie(tmp_path):
    p = tmp_path / "spool.jsonl"
    s = Spool(p, max_entries=3)
    for i in range(5):
        s.append({"n": i})
    righe = [json.loads(l) for l in p.read_text().splitlines() if l.strip()]
    assert [r["n"] for r in righe] == [2, 3, 4]


def test_riga_corrotta_non_blocca_il_drain(tmp_path):
    p = tmp_path / "spool.jsonl"
    p.write_text('{"n": 1}\nnon-json\n{"n": 2}\n')
    s = Spool(p)
    visti = []
    inviati = s.drain(lambda payload: visti.append(payload))
    assert inviati == 2
    assert [v["n"] for v in visti] == [1, 2]
