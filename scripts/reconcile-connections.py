#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Riconcilia le credenziali dall'ambiente al registro utenti.

Finora ogni connettore prendeva le credenziali dalle variabili d'ambiente del
compose: un solo account per servizio, uguale per tutti, invisibile
nell'interfaccia. Questo script le sposta in `brain_user_services`, attribuite
alla persona giusta, così diventano connessioni vere — modificabili dalla
dashboard, una per utente, senza toccare il server.

Va eseguito **dentro eri-brain-ingest**: è quel container ad avere in ambiente la
maggior parte delle credenziali (Immich, Wearables, Paperless, HiNotes…), che
eri-brain-api non vede affatto.

    docker exec eri-brain-ingest python /app/scripts/reconcile-connections.py
    docker exec eri-brain-ingest python /app/scripts/reconcile-connections.py --apply

Senza --apply non scrive nulla: elenca solo cosa farebbe, con i segreti
mascherati. Il registro ha comunque la precedenza sull'ambiente, quindi un campo
già configurato dalla UI non viene mai sovrascritto.
"""
import os, sys, argparse
import httpx

sys.path.insert(0, "/app/packages")
from brain_core import compat_env
from brain_core.connectors import registry as catalog

ERI_BRAIN_API_URL = compat_env.get("ERI_BRAIN_API_URL", "MEM0_API_URL", "MEM0_API", default="http://eri-brain-api:8050")  # compat:old-name
HEADERS = {}
if os.getenv("BRAIN_REST_TOKEN"):
    HEADERS["Authorization"] = f"Bearer {os.environ['BRAIN_REST_TOKEN']}"
if os.getenv("BRAIN_ADMIN_TOKEN"):
    HEADERS["X-Admin-Token"] = os.environ["BRAIN_ADMIN_TOKEN"]

# Variabile che indica a chi appartiene, storicamente, ciascun connettore.
OWNER_ENV = {
    "dawarich": "DAWARICH_OWNER", "immich": "IMMICH_OWNER",
    "wearables": "WEARABLES_OWNER", "hinotes": "HINOTES_OWNER",
    "monica": "MONICA_OWNER", "caldav": "CALDAV_OWNER",
    "nextcloud": "INGEST_USER", "paperless": "INGEST_USER",
    "siyuan": "SIYUAN_OWNER", "affine": "INGEST_USER",
}
PLACEHOLDERS = {"changeme", "your-token", "xxx", "todo", "none", "null"}


def env_config(service: str) -> dict:
    out = {}
    for key, var in (catalog.CONNECTORS.get(service, {}).get("env") or {}).items():
        v = (os.getenv(var, "") or "").strip()
        if v and v.lower() not in PLACEHOLDERS:
            out[key] = v
    return out


def owner_for(service: str) -> str:
    var = OWNER_ENV.get(service, "INGEST_USER")
    return (os.getenv(var, "") or os.getenv("INGEST_USER", "") or "").strip().lower()


def mask(service: str, cfg: dict) -> dict:
    return catalog.mask(service, cfg)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="scrive davvero nel registro")
    ap.add_argument("--only", default="", help="un solo connettore, per nome")
    args = ap.parse_args()

    try:
        users = {u["user_id"] for u in
                 httpx.get(f"{ERI_BRAIN_API_URL}/v1/users/", headers=HEADERS, timeout=20)
                      .json().get("results", []) if u.get("active")}
    except Exception as e:
        sys.exit(f"registro utenti non raggiungibile: {e}")

    planned, skipped, problems = [], [], []

    for service, meta in sorted(catalog.CONNECTORS.items()):
        if args.only and service != args.only:
            continue
        env_cfg = env_config(service)
        if not env_cfg:
            skipped.append((service, "nessuna variabile d'ambiente valorizzata"))
            continue

        shared = meta["scope"] == catalog.SCOPE_SHARED
        if shared:
            # Un connettore condiviso non appartiene a nessuno: scriverlo sotto
            # un utente sarebbe inerte, perché l'ingest lo legge da un'altra
            # tabella. Va su /v1/services/<nome>.
            try:
                r = httpx.get(f"{ERI_BRAIN_API_URL}/v1/services/{service}", headers=HEADERS, timeout=20)
                r.raise_for_status()
                existing = set(r.json().get("config") or {})
            except Exception as e:
                problems.append((service, f"lettura servizio condiviso fallita: {e}"))
                continue
            to_write = {k: v for k, v in env_cfg.items() if k not in existing}
            if not to_write:
                skipped.append((service, "già nel registro (condiviso)"))
                continue
            bad = catalog.validate(service, to_write)
            if bad:
                problems.append((service, "; ".join(bad)))
                continue
            planned.append((service, "(condiviso)", to_write))
            continue

        owner = owner_for(service)
        if not owner:
            problems.append((service, "proprietario non determinabile"))
            continue
        if owner not in users:
            problems.append((service, f"proprietario '{owner}' non è un utente attivo"))
            continue

        # Il registro vince: si riempiono solo i campi che non ci sono già.
        try:
            # raise_for_status è essenziale: senza, un 403 restituisce
            # {"detail": ...}, `existing` resta vuoto e lo script conclude che
            # non c'è nulla nel registro — riscrivendo anche ciò che c'è già.
            r = httpx.get(f"{ERI_BRAIN_API_URL}/v1/users/{owner}/services",
                          headers=HEADERS, timeout=20)
            r.raise_for_status()
            cur = r.json()
            existing = set((cur.get("services", {}).get(service, {}) or {}).get("config", {}))
            already = set((cur.get("services", {}).get(service, {}) or {}).get("from_env", []))
            existing -= already          # ciò che è "attuale" solo perché viene dall'ambiente
        except Exception as e:
            problems.append((service, f"lettura connessioni fallita: {e}"))
            continue

        to_write = {k: v for k, v in env_cfg.items() if k not in existing}
        if not to_write:
            skipped.append((service, f"già nel registro per {owner}"))
            continue

        bad = catalog.validate(service, to_write)
        if bad:
            problems.append((service, "; ".join(bad)))
            continue

        planned.append((service, owner, to_write))

    print("=" * 72)
    print("RICONCILIAZIONE  ambiente → registro utenti")
    print("=" * 72)
    for service, owner, cfg in planned:
        print(f"\n  {catalog.CONNECTORS[service]['label']}  →  {owner}")
        for k, v in sorted(mask(service, cfg).items()):
            print(f"      {k:<12} = {v}")
    if not planned:
        print("\n  nulla da migrare")

    if skipped:
        print("\n-- saltati --")
        for s, why in skipped:
            print(f"  {s:<14} {why}")
    if problems:
        print("\n-- da guardare --")
        for s, why in problems:
            print(f"  {s:<14} {why}")

    if not args.apply:
        print("\n(prova a vuoto — rilancia con --apply per scrivere)")
        return

    print("\n-- scrittura --")
    ok = fail = 0
    for service, owner, cfg in planned:
        url = (f"{ERI_BRAIN_API_URL}/v1/services/{service}" if owner == "(condiviso)"
               else f"{ERI_BRAIN_API_URL}/v1/users/{owner}/services/{service}")
        try:
            r = httpx.patch(url, headers={**HEADERS, "Content-Type": "application/json"},
                            json={"config": cfg}, timeout=30)
            r.raise_for_status()
            print(f"  ok    {service} → {owner}  ({', '.join(sorted(cfg))})")
            ok += 1
        except Exception as e:
            detail = getattr(getattr(e, "response", None), "text", "")
            print(f"  FALLITO {service} → {owner}: {e} {detail[:200]}")
            fail += 1
    print(f"\n{ok} scritte, {fail} fallite")
    print("Le variabili d'ambiente restano come ripiego: puoi svuotarle quando "
          "hai verificato che tutto funziona dal registro.")


if __name__ == "__main__":
    main()
