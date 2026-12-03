# SPDX-License-Identifier: AGPL-3.0-only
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

# ── Transformations ───────────────────────────────────────────────────────────
# Reusable prompts, with a name, applicable to a document. They were born to
# generalize mem0-ingest's autotag, which is a prompt HARD-WIRED in the code
# with fixed categories: to change it you touch the source and rebuild
# the image. Here the prompt is data, not code — it is created and modified
# from the API (and tomorrow from the dashboard) without touching anything.
#
# The result is STORED: applying the same transformation twice
# to the same document does not pay for a second model call, unless
# you explicitly ask to redo it. On an archive of tens of thousands
# of chunks this is not an optimization, it is the difference between usable and not.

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
        # Without the placeholder the transformation would run on nothing and
        # still return something plausible: the worst silent defect.
        # Better a 422 right away.
        raise HTTPException(422, "il prompt deve contenere il segnaposto {text}")  # prompt-lang:allow (API error shown to the owner)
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
    """Applies a transformation to a document and stores the result.

    `rifai=true` forces a new call to the model. Without it, an already
    computed result is returned from the cache: on an archive of tens of thousands
    of chunks this is not an optimization but the difference between usable and not.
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

    # `_REST_H` carries the bearer to eri-rag-api: without it, it answers 401 and the
    # document shows as "not found" — a misleading message for an
    # authentication problem. It is the same header used by /v1/ask a few lines above.
    async with httpx.AsyncClient(timeout=30, headers=_REST_H) as c:
        r = await c.get(f"{RAG_API}/v1/document/{doc_id}")
    if r.status_code != 200:
        if r.status_code in (401, 403):
            raise HTTPException(502, f"eri-rag-api ha rifiutato l'autenticazione ({r.status_code})")
        raise HTTPException(404, f"documento '{doc_id}' non trovato nel RAG ({r.status_code})")
    d = r.json()
    # eri-rag-api returns the document as ordered CHUNKS (`chunks`, each
    # with `index` and `text`), not as a single text: assuming a `text` field gave
    # "documento senza testo estraibile" on full documents — a message that
    # blamed the document instead of the reader.
    pezzi = d.get("chunks")
    if isinstance(pezzi, list) and pezzi:
        testo = "\n".join((c.get("text") or "") for c in
                          sorted(pezzi, key=lambda c: c.get("index", 0))).strip()
    else:
        testo = (d.get("text") or d.get("content") or "").strip()
    if not testo:
        # A document without text would still produce a plausible answer
        # from the model: it is exactly the silent defect these checks
        # exist to prevent.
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
        # Reasoning models put the text in reasoning_content when
        # content is empty: without this fallback the result disappears silently.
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


# Table creation lives HERE and not next to that of the user registry:
# up there the function is not yet defined and startup failed with a NameError
# swallowed by the try/except — the tables were not created and first use gave 500.
try:
    _ensure_transformations_tables()
except Exception as _e:
    print(f"transformations init failed (will retry on first request): {_e}")
