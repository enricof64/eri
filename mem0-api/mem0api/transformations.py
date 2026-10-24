"""Reusable named prompts applied to a document (/v1/transformations)."""

import httpx
import json
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from .config import RAG_API, _REST_H
from .store import get_pg_conn
from .identity import require_owner
from .llm import llm_conf

router = APIRouter()

# ── Trasformazioni ───────────────────────────────────────────────────────────
# Prompt riusabili, con un nome, applicabili a un documento. Nascono per
# generalizzare l'autotag di mem0-ingest, che e' un prompt CABLATO nel codice
# con categorie fisse: per cambiarlo si tocca il sorgente e si ricostruisce
# l'immagine. Qui il prompt e' un dato, non codice — si crea e si modifica
# dall'API (e domani dalla dashboard) senza toccare nulla.
#
# Il risultato viene MEMORIZZATO: applicare due volte la stessa trasformazione
# allo stesso documento non ripaga una seconda chiamata al modello, a meno che
# non si chieda esplicitamente di rifarla. Su un archivio di decine di migliaia
# di chunk questa non e' un'ottimizzazione, e' la differenza fra usabile e no.

def _ensure_transformations_tables():
    conn = get_pg_conn()
    try:
        with conn, conn.cursor() as cur:
            cur.execute("""
                CREATE TABLE IF NOT EXISTS brain_transformations (
                    slug        TEXT PRIMARY KEY,
                    name        TEXT NOT NULL,
                    description TEXT NOT NULL DEFAULT '',
                    prompt      TEXT NOT NULL,
                    output_kind TEXT NOT NULL DEFAULT 'text',
                    enabled     BOOLEAN NOT NULL DEFAULT true,
                    created_at  TIMESTAMPTZ DEFAULT now(),
                    updated_at  TIMESTAMPTZ DEFAULT now());
            """)
            cur.execute("""
                CREATE TABLE IF NOT EXISTS brain_transformation_results (
                    id          BIGSERIAL PRIMARY KEY,
                    slug        TEXT NOT NULL REFERENCES brain_transformations(slug) ON DELETE CASCADE,
                    doc_id      TEXT NOT NULL,
                    output      TEXT NOT NULL,
                    model       TEXT NOT NULL DEFAULT '',
                    created_at  TIMESTAMPTZ DEFAULT now(),
                    UNIQUE (slug, doc_id));
            """)
    finally:
        conn.close()


class TransformationIn(BaseModel):
    slug: str
    name: str
    prompt: str
    description: str = ""
    output_kind: str = "text"     # text | json
    enabled: bool = True


@router.get("/v1/transformations/")
def list_transformations():
    require_owner()
    conn = get_pg_conn()
    try:
        with conn, conn.cursor() as cur:
            cur.execute("""SELECT slug, name, description, prompt, output_kind, enabled,
                                  (SELECT count(*) FROM brain_transformation_results r
                                    WHERE r.slug = t.slug) AS applicazioni
                             FROM brain_transformations t ORDER BY name;""")
            righe = cur.fetchall()
    finally:
        conn.close()
    return {"results": [{"slug": r[0], "name": r[1], "description": r[2], "prompt": r[3],
                         "output_kind": r[4], "enabled": r[5], "applicazioni": r[6]}
                        for r in righe]}


@router.put("/v1/transformations/{slug}")
def upsert_transformation(slug: str, body: TransformationIn):
    require_owner()
    if "{text}" not in body.prompt:
        # Senza il segnaposto la trasformazione girerebbe sul nulla e
        # restituirebbe comunque qualcosa di plausibile: il difetto muto
        # peggiore. Meglio un 422 subito.
        raise HTTPException(422, "il prompt deve contenere il segnaposto {text}")
    if body.output_kind not in ("text", "json"):
        raise HTTPException(422, "output_kind deve essere 'text' o 'json'")
    conn = get_pg_conn()
    try:
        with conn, conn.cursor() as cur:
            cur.execute("""INSERT INTO brain_transformations
                              (slug, name, description, prompt, output_kind, enabled)
                           VALUES (%s,%s,%s,%s,%s,%s)
                           ON CONFLICT (slug) DO UPDATE SET
                              name=EXCLUDED.name, description=EXCLUDED.description,
                              prompt=EXCLUDED.prompt, output_kind=EXCLUDED.output_kind,
                              enabled=EXCLUDED.enabled, updated_at=now();""",
                        (slug, body.name, body.description, body.prompt,
                         body.output_kind, body.enabled))
    finally:
        conn.close()
    return {"ok": True, "slug": slug}


@router.delete("/v1/transformations/{slug}")
def delete_transformation(slug: str):
    require_owner()
    conn = get_pg_conn()
    try:
        with conn, conn.cursor() as cur:
            cur.execute("DELETE FROM brain_transformations WHERE slug=%s;", (slug,))
            n = cur.rowcount
    finally:
        conn.close()
    if not n:
        raise HTTPException(404, f"trasformazione '{slug}' inesistente")
    return {"ok": True, "deleted": slug}


@router.post("/v1/transformations/{slug}/apply")
async def apply_transformation(slug: str, doc_id: str, rifai: bool = False):
    """Applica una trasformazione a un documento e memorizza il risultato.

    `rifai=true` forza una nuova chiamata al modello. Senza, un risultato gia'
    calcolato viene restituito dalla cache: su un archivio di decine di migliaia
    di chunk questa non e' un'ottimizzazione ma la differenza fra usabile e no.
    """
    require_owner()
    conn = get_pg_conn()
    try:
        with conn, conn.cursor() as cur:
            cur.execute("SELECT prompt, output_kind, enabled FROM brain_transformations WHERE slug=%s;", (slug,))
            riga = cur.fetchone()
            if not riga:
                raise HTTPException(404, f"trasformazione '{slug}' inesistente")
            prompt_tmpl, output_kind, enabled = riga
            if not enabled:
                raise HTTPException(409, f"trasformazione '{slug}' disattivata")
            if not rifai:
                cur.execute("SELECT output, model, created_at FROM brain_transformation_results "
                            "WHERE slug=%s AND doc_id=%s;", (slug, doc_id))
                gia = cur.fetchone()
                if gia:
                    return {"slug": slug, "doc_id": doc_id, "output": gia[0],
                            "model": gia[1], "cached": True, "created_at": gia[2].isoformat()}
    finally:
        conn.close()

    # `_REST_H` porta il bearer verso eri-rag-api: senza, risponde 401 e il
    # documento risulta "non trovato" — messaggio fuorviante su un problema di
    # autenticazione. E' lo stesso header usato da /v1/ask poche righe piu' su.
    async with httpx.AsyncClient(timeout=30, headers=_REST_H) as c:
        r = await c.get(f"{RAG_API}/v1/document/{doc_id}")
    if r.status_code != 200:
        if r.status_code in (401, 403):
            raise HTTPException(502, f"eri-rag-api ha rifiutato l'autenticazione ({r.status_code})")
        raise HTTPException(404, f"documento '{doc_id}' non trovato nel RAG ({r.status_code})")
    d = r.json()
    # eri-rag-api restituisce il documento a CHUNK ordinati (`chunks`, ognuno
    # con `index` e `text`), non come testo unico: assumere un campo `text` dava
    # "documento senza testo estraibile" su documenti pieni — un messaggio che
    # accusava il documento invece del lettore.
    pezzi = d.get("chunks")
    if isinstance(pezzi, list) and pezzi:
        testo = "\n".join((c.get("text") or "") for c in
                          sorted(pezzi, key=lambda c: c.get("index", 0))).strip()
    else:
        testo = (d.get("text") or d.get("content") or "").strip()
    if not testo:
        # Un documento senza testo produrrebbe comunque una risposta plausibile
        # del modello: e' esattamente il difetto muto che questi controlli
        # esistono per evitare.
        raise HTTPException(422, f"documento '{doc_id}' senza testo estraibile")

    base, key, model = llm_conf("autotag")
    prompt = prompt_tmpl.replace("{text}", testo[:24000]).replace("{title}", (d.get("title") or "")[:300])
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(connect=5.0, read=180.0, write=10.0, pool=5.0)) as c:
            resp = await c.post(f"{base}/chat/completions",
                headers={"Authorization": f"Bearer {key}"},
                json={"model": model, "temperature": 0.2, "max_tokens": 3000,
                      "chat_template_kwargs": {"enable_thinking": False},
                      "messages": [{"role": "user", "content": prompt}]})
        if resp.status_code != 200:
            raise HTTPException(502, f"il modello ha risposto {resp.status_code}: {resp.text[:200]}")
        msg = resp.json()["choices"][0]["message"]
        # I modelli di ragionamento mettono il testo in reasoning_content quando
        # content e' vuoto: senza questo ripiego il risultato sparisce in silenzio.
        out = (msg.get("content") or msg.get("reasoning_content") or "").strip()
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(502, f"chiamata al modello fallita: {e}")

    if not out:
        raise HTTPException(502, "il modello ha restituito una risposta vuota")
    if output_kind == "json":
        try:
            json.loads(out)
        except Exception:
            raise HTTPException(502, f"attesa una risposta JSON, ricevuto: {out[:200]}")

    conn = get_pg_conn()
    try:
        with conn, conn.cursor() as cur:
            cur.execute("""INSERT INTO brain_transformation_results (slug, doc_id, output, model)
                           VALUES (%s,%s,%s,%s)
                           ON CONFLICT (slug, doc_id) DO UPDATE SET
                             output=EXCLUDED.output, model=EXCLUDED.model, created_at=now();""",
                        (slug, doc_id, out, model))
    finally:
        conn.close()
    return {"slug": slug, "doc_id": doc_id, "output": out, "model": model, "cached": False}


@router.get("/v1/transformations/{slug}/results")
def transformation_results(slug: str, limit: int = 50):
    require_owner()
    conn = get_pg_conn()
    try:
        with conn, conn.cursor() as cur:
            cur.execute("""SELECT doc_id, output, model, created_at
                             FROM brain_transformation_results
                            WHERE slug=%s ORDER BY created_at DESC LIMIT %s;""", (slug, limit))
            righe = cur.fetchall()
    finally:
        conn.close()
    return {"results": [{"doc_id": r[0], "output": r[1], "model": r[2],
                         "created_at": r[3].isoformat()} for r in righe]}


# La creazione delle tabelle sta QUI e non accanto a quella del registro utenti:
# lassu' la funzione non e' ancora definita e l'avvio falliva con un NameError
# inghiottito dal try/except — le tabelle non nascevano e il primo uso dava 500.
try:
    _ensure_transformations_tables()
except Exception as _e:
    print(f"transformations init failed (will retry on first request): {_e}")
