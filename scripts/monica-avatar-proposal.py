#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Monica Avatar Proposal — PROPOSAL ONLY, applies nothing.

Matches Immich named people to Monica contacts by exact lowercase name and
writes a Markdown report (avatar-proposals.md) describing, for each match,
the verified API calls that WOULD set the Immich face thumbnail as the
Monica contact avatar. Nothing is written to Monica or Immich.

Matching rules (a person must resolve to exactly ONE contact):
  1. exact lowercase `complete_name`
  2. fallback: exact lowercase "first_name last_name"
Anything ambiguous or unmatched ends up in the "esclusi" section.

Verified Monica avatar flow (from ApiAvatarController + UpdateAvatar rules):
  1. POST /api/photos          multipart: contact_id=<id>, photo=<jpeg file>
  2. PUT  /api/contacts/{id}/avatar   JSON: {"source": "photo", "photo_id": <id>}

Ends with a WhatsApp one-liner push about the number of ready matches.
"""

import hashlib
import hmac
import json
import os
import subprocess
import sys
from datetime import datetime, timezone

import requests

IMMICH_URL = "http://localhost:2283"
MONICA_URL = "http://localhost:8092"
# brain-assist push endpoint (docker-compose.yml publishes it on 127.0.0.1:8790);
# ERI_PUSH_URL (or the legacy HERMES_PUSH_URL) in the env file overrides it.
DEFAULT_PUSH_URL = "http://127.0.0.1:8790/v1/internal/push/push"
SECOND_BRAIN_ENV = os.environ.get("SECOND_BRAIN_ENV_FILE", "/etc/second-brain/second_brain.env")
REPORT_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "avatar-proposals.md")


def container_env(container: str, var: str) -> str:
    return subprocess.run(["docker", "exec", container, "printenv", var],
                          capture_output=True, text=True, check=True).stdout.strip()


def push_whatsapp(message: str) -> bool:
    try:
        # ERI_PUSH_* first; the legacy HERMES_PUSH_* names still work.
        env = {}
        with open(SECOND_BRAIN_ENV) as f:
            for line in f:
                k, sep, v = line.partition("=")
                if sep and v.strip():
                    env.setdefault(k, v.strip())
        url = env.get("ERI_PUSH_URL") or env.get("HERMES_PUSH_URL") or DEFAULT_PUSH_URL
        secret = env.get("ERI_PUSH_SECRET") or env.get("HERMES_PUSH_SECRET")
        if not secret:
            print("WARNING: ERI_PUSH_SECRET not set: notification NOT sent", file=sys.stderr)
            return False
        body = json.dumps({"message": message}, ensure_ascii=False).encode()
        sig = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
        r = requests.post(url, data=body, timeout=10,
                          headers={"Content-Type": "application/json",
                                   "X-Hub-Signature-256": f"sha256={sig}"})
        return r.status_code == 200
    except Exception as e:  # noqa: BLE001
        print(f"push failed: {e}", file=sys.stderr)
        return False


def fetch_immich_people(api_key: str) -> list[dict]:
    r = requests.get(f"{IMMICH_URL}/api/people", params={"withHidden": "false"},
                     headers={"x-api-key": api_key}, timeout=30)
    r.raise_for_status()
    return [p for p in r.json()["people"] if (p.get("name") or "").strip()]


def fetch_monica_contacts(token: str) -> list[dict]:
    contacts, page, last = [], 1, 1
    while page <= last:
        r = requests.get(f"{MONICA_URL}/api/contacts",
                         params={"limit": 100, "page": page},
                         headers={"Authorization": f"Bearer {token}"}, timeout=30)
        r.raise_for_status()
        data = r.json()
        contacts += data["data"]
        last = data["meta"]["last_page"]
        page += 1
    return contacts


def verify_thumbnail(api_key: str, person_id: str) -> bool:
    try:
        r = requests.get(f"{IMMICH_URL}/api/people/{person_id}/thumbnail",
                         headers={"x-api-key": api_key}, timeout=15)
        return r.status_code == 200 and r.headers.get("Content-Type", "").startswith("image/")
    except requests.RequestException:
        return False


def main() -> int:
    immich_key = container_env("eri-brain-ingest", "IMMICH_API_KEY")
    monica_token = container_env("eri-brain-api", "MONICA_TOKEN")

    people = fetch_immich_people(immich_key)
    contacts = fetch_monica_contacts(monica_token)
    print(f"Immich named people: {len(people)} — Monica contacts: {len(contacts)}")

    by_complete: dict[str, list[dict]] = {}
    by_firstlast: dict[str, list[dict]] = {}
    for c in contacts:
        cn = (c.get("complete_name") or "").strip().lower()
        if cn:
            by_complete.setdefault(cn, []).append(c)
        fl = " ".join(x for x in [(c.get("first_name") or "").strip(),
                                  (c.get("last_name") or "").strip()] if x).lower()
        if fl:
            by_firstlast.setdefault(fl, []).append(c)

    matches, excluded = [], []
    for p in people:
        name = p["name"].strip()
        key = name.lower()
        cands, rule = by_complete.get(key, []), "complete_name"
        if not cands:
            cands, rule = by_firstlast.get(key, []), "first_name last_name"
        if len(cands) == 1:
            matches.append((p, cands[0], rule))
        elif len(cands) > 1:
            ids = ", ".join(str(c["id"]) for c in cands)
            excluded.append((name, f"ambiguo: {len(cands)} contatti Monica ({ids})"))
        else:
            excluded.append((name, "nessun contatto Monica con nome esatto"))

    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    lines = [
        "# Proposta avatar Monica ← Immich",
        "",
        f"Generato: {now} — **solo proposta, nessuna modifica applicata**.",
        "",
        f"Persone Immich con nome: {len(people)} — Contatti Monica: {len(contacts)} — "
        f"Abbinamenti pronti: **{len(matches)}** — Esclusi: {len(excluded)}",
        "",
        "## Come verrebbe applicato (endpoint verificati su Monica, non eseguiti)",
        "",
        "Per ogni abbinamento, due chiamate (token: `docker exec eri-brain-api printenv MONICA_TOKEN`):",
        "",
        "```",
        "# 1. scarica il volto da Immich",
        "GET http://localhost:2283/api/people/{immich_person_id}/thumbnail",
        "    header: x-api-key: $IMMICH_API_KEY            → image/jpeg",
        "",
        "# 2. carica la foto sul contatto Monica",
        "POST http://localhost:8092/api/photos",
        "     header: Authorization: Bearer $MONICA_TOKEN",
        "     multipart/form-data: contact_id=<contact_id>, photo=<file jpeg>",
        "     → risposta: data.id = <photo_id>",
        "",
        "# 3. imposta la foto come avatar",
        "PUT http://localhost:8092/api/contacts/{contact_id}/avatar",
        "    header: Authorization: Bearer $MONICA_TOKEN, Content-Type: application/json",
        '    body: {"source": "photo", "photo_id": <photo_id>}',
        "```",
        "",
        "(Regole validate nel codice Monica, `UpdateAvatar::rules()`: `source` ∈ "
        "{adorable, gravatar, photo}; `photo_id` required_if source=photo.)",
        "",
        "## Abbinamenti pronti",
        "",
        "| Persona | Immich person id | Monica contact id | Regola match | Thumbnail |",
        "|---|---|---|---|---|",
    ]
    for p, c, rule in sorted(matches, key=lambda m: m[0]["name"].lower()):
        thumb = f"{IMMICH_URL}/api/people/{p['id']}/thumbnail"
        ok = verify_thumbnail(immich_key, p["id"])
        lines.append(f"| {p['name']} | `{p['id']}` | {c['id']} | {rule} | "
                     f"[{'OK' if ok else 'NON RAGGIUNGIBILE'}]({thumb}) |")

    lines += ["", "## Esclusi", ""]
    if excluded:
        lines += ["| Persona Immich | Motivo |", "|---|---|"]
        lines += [f"| {n} | {reason} |" for n, reason in sorted(excluded)]
    else:
        lines.append("Nessuno.")
    lines.append("")

    with open(REPORT_FILE, "w") as f:
        f.write("\n".join(lines))
    print(f"Report: {REPORT_FILE} — {len(matches)} abbinamenti, {len(excluded)} esclusi")

    ok = push_whatsapp(f"📸→👤 Proposta avatar: {len(matches)} abbinamenti pronti, "
                       f"vedi avatar-proposals.md")
    print(f"WhatsApp push: {'delivered' if ok else 'FAILED'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
