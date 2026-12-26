#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Seed the SHADOW database (project eribench) with a synthetic corpus of ~50k chunks (phase 0.7c).

  python3 seed_corpus.py [--chunks 50000] [--user bench] [--seed 42]      (shadow must be up and healthy)

Everything here is INVENTED: three made-up people (Alice, Bob, Carla), made-up firms and amounts, mixed Italian/French
text so the `simple` and `italian` full-text indexes do real work. No real data, no real names, ever.
Rows are written like server.py's ingest writes them (same payload keys, ~800-char chunks, chunk 0 of every document
carries doc_date so the partial indexes are populated), straight into eri_rag with SQL COPY + a server-side random
unit vector (fixed setseed). The HNSW and FTS indexes are dropped before the load and rebuilt after (inserting 50k
rows one by one into HNSW takes much longer than building it once). Prints a JSON summary (rows, seconds, index
build time) and VERIFIES the count.
"""
import argparse, io, json, random, subprocess, sys, time

PEOPLE = ["Alice Martin", "Bob Rossi", "Carla Dupont"]
SOURCES = [("paperless", "pdf"), ("nextcloud", "md"), ("siyuan", "md"), ("monica", "txt"), ("calendar", "ics"), ("immich", "txt")]
IT = ("contratto di affitto|fattura n. {n} del mese scorso|bolletta della luce e del gas|assicurazione auto rinnovata|"
      "dichiarazione dei redditi presentata|estratto conto della banca|visita medica programmata|garanzia della lavatrice|"
      "riunione con il commercialista|iscrizione alla palestra|rimborso spese di viaggio|verbale dell'assemblea condominiale|"
      "preventivo per la ristrutturazione|ricevuta del pagamento|promemoria per il rinnovo del passaporto").split("|")
FR = ("le contrat de bail|la facture du mois dernier|la taxe fonciere de l'annee|le relevé de compte|le rendez-vous chez le medecin|"
      "l'attestation d'assurance habitation|le courrier de la mairie|la déclaration de revenus|la garantie du lave-linge|"
      "le devis des travaux|le remboursement de la mutuelle|la convocation a l'assemblee generale").split("|")
FILL = ("come concordato con {p} abbiamo verificato gli importi e le scadenze; l'importo totale e' di {e} euro, da versare entro il {d}. "
        "{p} a confirme par courrier que le dossier est complet et que le montant de {e} euros sera regle avant le {d}. "
        "Note: {p} ricordera' di allegare la copia firmata. Merci de conserver ce document avec les autres pieces. ").split(". ")


def make_chunk(rng, doc_no, k):
    p = rng.choice(PEOPLE)
    parts = []
    while sum(len(x) for x in parts) < 760:
        topic = rng.choice(IT + FR).format(n=rng.randint(1000, 99999))
        sent = rng.choice(FILL).format(p=p, e=rng.randint(20, 9000), d=f"{rng.randint(1, 28):02d}/{rng.randint(1, 12):02d}/2026")
        parts.append(f"{topic}: {sent}.")
    return " ".join(parts)[:820], p


def psql(sql, stdin=None):
    r = subprocess.run(["docker", "exec", "-i", "eribench-postgres-1", "psql", "-U", "mem0", "-d", "mem0", "-v", "ON_ERROR_STOP=1", "-qAt", "-c", sql],
                       input=stdin, capture_output=True, text=True)
    if r.returncode:
        sys.exit(f"psql failed: {r.stderr.strip()[:500]}")
    return r.stdout.strip()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--chunks", type=int, default=50000)
    ap.add_argument("--user", default="bench")
    ap.add_argument("--seed", type=int, default=42)
    a = ap.parse_args()
    rng = random.Random(a.seed)
    t0 = time.time()
    before = int(psql("SELECT count(*) FROM eri_rag"))
    buf, n, doc = io.StringIO(), 0, 0
    while n < a.chunks:
        src, ft = SOURCES[doc % len(SOURCES)]
        total = rng.randint(2, 14)
        for k in range(total):
            if n >= a.chunks:
                break
            text, who = make_chunk(rng, doc, k)
            payload = {"text": text, "source": src, "title": f"Documento {doc} ({who.split()[0]})", "doc_id": f"{src}/synthetic-{doc}",
                       "chunk_index": k, "part_index": 0, "part_total": 1, "file_type": ft, "user_id": a.user,
                       "content_hash": f"h{doc:08x}", "pipeline_version": "v1", "status": "active"}
            if k == 0:
                payload["doc_date"] = f"2026-{1 + doc % 12:02d}-{1 + doc % 28:02d}"
            js = json.dumps(payload, ensure_ascii=False).replace("\\", "\\\\")   # COPY text format: escape backslashes
            buf.write(js + "\n")
            n += 1
        doc += 1
    psql("DROP INDEX IF EXISTS eri_rag_hnsw; DROP INDEX IF EXISTS eri_rag_fts; DROP INDEX IF EXISTS eri_rag_fts_it;")
    t1 = time.time()
    # one session: stage the payloads, then build the rows with a random unit vector each
    script = ("SET maintenance_work_mem='512MB'; SELECT setseed(0.42);\n"
              "CREATE TEMP TABLE stage (payload jsonb);\n"
              "COPY stage (payload) FROM STDIN;\n" + buf.getvalue() + "\\.\n"
              "INSERT INTO eri_rag (embedding, payload) SELECT l2_normalize(v.e::vector), s.payload FROM stage s, "
              "LATERAL (SELECT array_agg(random() - 0.5) AS e FROM generate_series(1, 1024) WHERE s.payload IS NOT NULL) v;\n")
    r = subprocess.run(["docker", "exec", "-i", "eribench-postgres-1", "psql", "-U", "mem0", "-d", "mem0", "-v", "ON_ERROR_STOP=1", "-q"],
                       input=script, capture_output=True, text=True)
    if r.returncode:
        sys.exit(f"seed failed: {r.stderr.strip()[:800]}")
    t2 = time.time()
    psql("SET maintenance_work_mem='512MB'; SET max_parallel_maintenance_workers=0; CREATE INDEX eri_rag_hnsw ON eri_rag USING hnsw (embedding vector_cosine_ops)")
    t3 = time.time()
    psql("CREATE INDEX eri_rag_fts ON eri_rag USING gin (to_tsvector('simple', payload->>'text'))")
    psql("CREATE INDEX eri_rag_fts_it ON eri_rag USING gin (to_tsvector('italian', payload->>'text'))")
    psql("ANALYZE eri_rag")
    t4 = time.time()
    after = int(psql("SELECT count(*) FROM eri_rag"))
    docs = int(psql("SELECT count(*) FROM eri_rag WHERE payload->>'chunk_index'='0'"))
    out = {"requested": a.chunks, "rows_before": before, "rows_after": after, "seeded": after - before, "documents": docs,
           "seconds_load": round(t2 - t1, 1), "seconds_hnsw": round(t3 - t2, 1), "seconds_fts_analyze": round(t4 - t3, 1),
           "seconds_total": round(t4 - t0, 1), "synthetic": True}
    print(json.dumps(out))
    if after - before != a.chunks:
        sys.exit("count mismatch")


if __name__ == "__main__":
    main()
