"""LLM endpoint configuration and JSON extraction from model output."""

import json
import os
from .identity import registry

# ── Semantic knowledge graph (LLM entities + relations → Kuzu + snapshot) ─────
# The old /v1/graph/ builds a noisy regex co-occurrence graph live on every
# request. This replaces it with real, typed entity+relation extraction (LLM),
# cached per-memory in Postgres so rebuilds are cheap, mirrored into Kuzu, and
# served to the dashboard as a precomputed snapshot (no live recompute).

def llm_conf(purpose: str = "") -> tuple:
    """(base_url, api_key, model) del modello generativo — registro, poi ambiente.

    Erano tre costanti lette all'import. Risolverle a ogni chiamata è ciò che
    rende il modello configurabile dal pannello senza riavviare il contenitore:
    `registry()` ha già una cache di 60 secondi, quindi il costo è una lettura
    di dizionario e il ritardo massimo fra il salvataggio e l'effetto è un
    minuto.

    `purpose` seleziona un modello specializzato ('distill', 'autotag') quando
    configurato, ripiegando sul generale: serve a mandare il lavoro di volume su
    un modello più economico senza cambiare il resto.

    Il ripiego sull'ambiente non è transitorio: un'installazione che preferisce
    tenere tutto in `.env` non deve mai aprire il pannello.
    """
    cfg = (registry().get("shared") or {}).get("llm") or {}
    base = (cfg.get("base_url") or os.getenv("LLM_BASE_URL", "")).rstrip("/")
    key = cfg.get("api_key") or os.getenv("LLM_API_KEY") or "dummy"
    model = ""
    if purpose:
        model = cfg.get(f"{purpose}_model") or os.getenv(f"{purpose.upper()}_MODEL", "")
    model = model or cfg.get("model") or os.getenv("LLM_MODEL", "")
    return base, key, model

def _extract_json(s: str) -> dict:
    if not s: return {}
    i, j = s.find("{"), s.rfind("}")
    if i < 0 or j <= i: return {}
    try: return json.loads(s[i:j+1])
    except Exception: return {}
