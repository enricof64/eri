# SPDX-License-Identifier: AGPL-3.0-only
"""The health knowledge base: seed, Italian search, attribution."""
from health_agent import sapere


def _q(q, n=3):
    import asyncio
    m = sapere.get()
    return asyncio.run(sapere.search(m, q, n))


def test_seed_is_ingested_with_attribution(client):
    m = sapere.get()
    assert m.count("seme") >= 40
    for r in m.db.execute("SELECT source, license FROM chunks WHERE kind='seme'"):
        assert r[0] and r[1]


def test_italian_queries(client):
    hits = _q("ferritina bassa stanchezza")
    assert any("ferritina" in h["text"].lower() for h in hits)
    hits = _q("quanto magnesio al massimo negli integratori")
    assert any("250 mg" in h["text"] for h in hits)
    hits = _q("hrv bassa da giorni cosa significa")
    assert any("HRV" in h["text"] for h in hits)
    hits = _q("numero emergenza francia")
    assert any("SAMU" in h["text"] for h in hits)
    hits = _q("paracetamolo dose massima")
    assert any("3 g" in h["text"] for h in hits)


def test_format_cites_source(client):
    m = sapere.get()
    import asyncio
    t = sapere.format_hits("creatina", asyncio.run(sapere.search(m, "creatina", 2)))
    assert "Fonte:" in t and "licenza" in t
    assert "non ho trovato" in sapere.format_hits("zzz", [])
