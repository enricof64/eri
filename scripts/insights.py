#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Generatore degli insight del brain — il job notturno dietro la card in home.

    BRAIN_INSIGHTS_ENABLED=1 python3 insights.py          scrive
    DRY_RUN=1 python3 insights.py                         non scrive niente
    python3 insights.py --dry-run                         idem

COS'E' E COSA NON E'
--------------------
Non è un riuso di `memory-hygiene.py`, ed è bene dirlo subito perché l'handoff
del refactoring UI sosteneva il contrario. Quello è un job MENSILE che chiede a
un modello una review IN PROSA e la scrive come voce di journal: niente id per
item, niente `action.kind`, niente deduplica, niente modo di «ignorare» una
riga. Qui serve l'opposto — JSON strutturato, un'identità stabile per ogni
segnalazione, e la garanzia che ciò che l'utente scarta resti scartato.
Convivono senza sovrapporsi: la review mensile racconta lo stato del deposito a
una persona che la legge tutta, questo produce al massimo cinque righe che
devono reggere in home ogni mattina.

SPENTO DI DEFAULT, E NON PER PRUDENZA GENERICA
----------------------------------------------
Il piano di refactoring UI (§8.1) raccomandava di non costruire affatto questa
funzione, con una motivazione che resta valida: «una "contraddizione" falsa
positiva mostrata in home ogni mattina erode la fiducia nell'intero prodotto più
di quanto la card valga». `BRAIN_INSIGHTS_ENABLED=0` è il valore di fabbrica:
senza quella variabile questo script non scrive una riga e la rotta risponde con
una lista vuota. Chi la accende lo fa dopo aver guardato l'output di un
`DRY_RUN` sui propri dati — che è il motivo per cui il dry-run funziona anche a
funzione spenta.

TRE FILTRI CONTRO IL FALSO POSITIVO
-----------------------------------
1. **Le prove sono indici, non id.** Il modello riceve un elenco numerato e cita
   `"i": [3, 17]`. Un indice fuori intervallo è riconoscibile con certezza e
   butta l'insight; un UUID inventato — e un modello locale che deve ricopiarne
   quattro ne inventa — sarebbe indistinguibile da uno vero.
2. **Nessun insight senza prove.** `brain_core.facts.insights.build_insight`
   rifiuta tutto ciò che non cita almeno una memoria esistente. In lettura,
   `GET /v1/insights` risolve di nuovo le prove: una memoria cancellata dopo la
   generazione fa sparire l'insight invece di lasciarlo in home a citare il
   nulla.
3. **Chiave stabile e deduplica.** Stesso modulo: la chiave è una `fact_key`
   derivata dal contenuto, quindi «Ignora» sopravvive alla rigenerazione, e la
   stessa segnalazione emessa due volte nella stessa risposta resta una.
   I test sono in `packages/brain_core/facts/test_insights.py`.

QUANDO L'LLM NON C'E'
---------------------
Non esplode e non cancella niente: registra l'utente saltato e prosegue. La
potatura delle segnalazioni non più valide avviene SOLO per gli utenti su cui il
modello ha davvero risposto — altrimenti un'ora di LLM giù avrebbe svuotato la
card di tutti, che è il modo più rapido di far sembrare rotto qualcosa che
funziona.

Postgres si raggiunge con `docker exec psql`, lo stesso schema di
`full-consolidation.py` e `backfill-fact-keys.py`: il database mem0 non pubblica
una porta sull'host e vive su una rete docker interna, quindi una connessione
psycopg2 a un host indovinato raggiunge *un altro* Postgres.
"""
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "packages"))
from brain_core import compat_env  # noqa: E402
from brain_core.facts.insights import from_llm_items  # noqa: E402
from brain_core.facts import beliefs as _beliefs  # noqa: E402

import _secrets  # noqa: E402
import _spaces  # noqa: E402

ERI_BRAIN_API_URL = compat_env.get("ERI_BRAIN_API_URL", "MEM0_API_URL", "MEM0_API", default="http://localhost:8050")  # compat:old-name
LLM_URL = _secrets.llm_chat_url()
LLM_MODEL = _secrets.llm_model()
LLM_KEY = _secrets.get("LITELLM_KEY", "LLM_API_KEY", "GRAPHIFY_LLM_KEY")

PG_CONTAINER = _secrets.pg_container()
PG_USER = os.getenv("POSTGRES_USER", "mem0")
PG_DB = os.getenv("POSTGRES_DB", "mem0")

ENABLED = (os.getenv("BRAIN_INSIGHTS_ENABLED") or "0").strip().lower() \
          not in ("", "0", "false", "no", "off")
DRY_RUN = os.getenv("DRY_RUN", "") not in ("", "0") or "--dry-run" in sys.argv

# Quante memorie si mostrano al modello per utente. Oltre questa soglia il
# prompt smette di entrare nella finestra utile e la qualità crolla molto prima
# di quanto crolli il conteggio dei token.
MAX_MEMORIES = int(os.getenv("INSIGHTS_MAX_MEMORIES", "160"))
# Sotto questa soglia non si chiede niente: su dieci memorie una
# "contraddizione" è quasi sempre il modello che riempie il vuoto.
MIN_MEMORIES = int(os.getenv("INSIGHTS_MIN_MEMORIES", "20"))
MAX_PER_USER = int(os.getenv("INSIGHTS_MAX_PER_USER", "5"))

# SPEC 807 M5, the reflect step: OFF unless BRAIN_BELIEFS_ENABLED and BRAIN_REFLECT_ENABLED are both on. Budgeted:
# at most REFLECT_MAX_LLM_CALLS model calls and REFLECT_MAX_NEW new beliefs per run (one call per person). It runs in
# this nightly job, so it inherits its schedule (the other nightly jobs wait for an idle GPU) and its dry run.
REFLECT_MAX_LLM_CALLS = int(os.getenv("REFLECT_MAX_LLM_CALLS", "3"))
REFLECT_MAX_NEW = int(os.getenv("REFLECT_MAX_NEW", "5"))
REFLECT_RECENT = int(os.getenv("REFLECT_RECENT", "80"))

# Memorie che non sono fatti personali: la review non le guarda, per lo stesso
# motivo per cui non le guardano consolidate.py e full-consolidation.py.
SKIP_TYPES = {"coding_session", "coding_lesson", "journal"}
SKIP_TAGS = {"l2-scenario", "l3-persona", "digest", "journal-digest", "hygiene",
             "consolidation", "supersession", "archived-memory", "superseded", "archived",
             "audio-diary"}


# ── REST verso eri-brain-api (stesso token di servizio degli altri job) ───────────
def _load_rest_token():
    return _secrets.get("BRAIN_REST_TOKEN")


class _BrainAuth(urllib.request.BaseHandler):
    _tok = _load_rest_token()

    def http_request(self, req):
        if self._tok and req.full_url.startswith(ERI_BRAIN_API_URL) and not req.has_header("Authorization"):
            req.add_header("Authorization", f"Bearer {self._tok}")
        if req.full_url.startswith(ERI_BRAIN_API_URL):
            # SPEC §60: inside _spaces.acting_in(<work scope>) the space's header
            for k, v in _spaces.header().items():
                req.add_header(k, v)
        return req


urllib.request.install_opener(urllib.request.build_opener(_BrainAuth))


def api_get(path, timeout=30):
    with urllib.request.urlopen(f"{ERI_BRAIN_API_URL}{path}", timeout=timeout) as r:
        return json.load(r)


# ── Postgres ────────────────────────────────────────────────────────────────
def sql(query):
    return subprocess.run(
        ["docker", "exec", "-i", PG_CONTAINER, "psql", "-U", PG_USER,
         "-d", PG_DB, "-t", "-A", "-F", "\t"],
        input=query, capture_output=True, text=True, check=True).stdout


def _s(value):
    """Un literal SQL, o NULL. Unica via per far entrare un testo in una query."""
    if value is None or value == "":
        return "NULL"
    return "'" + str(value).replace("'", "''") + "'"


def _arr(values):
    return "ARRAY[" + ",".join(_s(v) for v in values) + "]::text[]" if values else "'{}'::text[]"


def ensure_schema():
    """Applica la migrazione 0004, che è idempotente per costruzione.

    Legge il file invece di ricopiarne il contenuto: una terza copia dello
    schema (dopo la migrazione e la `_ensure_insights_tables` di server.py) è
    una copia di troppo, ed è quella che si dimentica di aggiornare.
    """
    ddl = (Path(__file__).resolve().parent.parent / "packages" / "brain_core" / "db"
           / "migrations" / "0004_brain_insights.sql")
    if not ddl.exists():
        raise SystemExit(f"manca {ddl}: applica le migrazioni con brain_core/db/migrate.py")
    sql(ddl.read_text(encoding="utf-8"))


# ── LLM ─────────────────────────────────────────────────────────────────────
PROMPT = """You are reviewing the %(kind)s memory store of '%(user)s' to produce AT MOST %(max)d insights for a dashboard home card. Fewer is better. An empty list is a perfectly good answer and is what you must return unless something is genuinely worth a person's attention.

Each numbered line below is one stored memory.

Report only these three kinds:
- "contradiction": two or more memories state incompatible values of the SAME single-valued fact (one salary, one address, one employer). Different values at different times are NOT a contradiction; neither are two facts that simply coexist.
- "novelty": a fact that is clearly new and consequential compared to what the rest of the store says.
- "suggestion": a concrete, checkable action the person could take about their memories (merge these, verify that).

For each one return an object with:
  "i":       array of the NUMBERS of the memories that prove it (at least one, at most 6). Use the numbers shown, never invent identifiers.
  "type":    contradiction | novelty | suggestion
  "subject": a stable snake_case key naming the ONE thing the insight is about, in the style of a fact key: salary_net_monthly, home_address, employer, electricity_power_kva. It must be identical every time this same insight is regenerated, so name the FACT, never the wording and never the date. Never umbrella keys like finance_info or contract_details.
  "text":    one sentence, max 200 characters, in the same language as the memories it cites. State what is wrong or new, not what you did.
  "action":  optional, {"kind": "open_memory", "payload": {"id": "<memory number>"}} or omit it entirely.

If you are not sure, leave it out. A wrong insight shown every morning costs far more than a missing one.

Return JSON only, exactly this shape, no commentary:
{"insights": [ ... ]}

MEMORIES:
%(listing)s
"""


def llm(prompt, max_tokens=4000):
    """Una chiamata, con lo schema forzato quando il server lo supporta.

    `response_format` è un parametro che non tutti i backend OpenAI-compatibili
    accettano (llama.cpp lo ignora, alcune versioni di vLLM rispondono 400): se
    lo rifiuta si riprova senza. Il prompt chiede comunque JSON e la risposta
    passa comunque dal parser tollerante — lo schema forzato riduce il rumore,
    non è l'unica difesa.
    """
    headers = {"Content-Type": "application/json"}
    if LLM_KEY:
        headers["Authorization"] = f"Bearer {LLM_KEY}"
    base = {"model": LLM_MODEL, "max_tokens": max_tokens, "temperature": 0.1,
            "messages": [{"role": "user", "content": prompt}]}
    for payload in ({**base, "response_format": {"type": "json_object"}}, base):
        req = urllib.request.Request(LLM_URL, method="POST", headers=headers,
                                     data=json.dumps(payload).encode())
        try:
            with urllib.request.urlopen(req, timeout=300) as r:
                msg = json.load(r)["choices"][0]["message"]
            # Il `content` e non il `reasoning_content`: un modello che ragiona
            # spende il budget nel ragionamento e può lasciare `content` vuoto
            # (§4.2 del piano). Qui un vuoto è «nessun insight», non un errore.
            return msg.get("content") or ""
        except urllib.error.HTTPError as e:
            if e.code != 400 or payload is base:
                raise
    return ""


def parse_items(text):
    """Gli oggetti insight dalla risposta, comunque il modello l'abbia avvolta.

    Stessa scansione di `full-consolidation.py`: i modelli che ragionano
    seppelliscono la risposta nella prosa, quindi si cerca l'ultimo frammento
    JSON che si lascia interpretare, sia esso `{"insights": [...]}` o un array
    nudo.
    """
    text = (text or "").strip()
    if not text:
        return []
    candidates = []
    for op, cl in (("{", "}"), ("[", "]")):
        opens = [i for i, ch in enumerate(text) if ch == op]
        closes = [i for i, ch in enumerate(text) if ch == cl]
        for i in reversed(opens[-40:]):
            for j in reversed([c for c in closes if c > i][:40]):
                try:
                    candidates.append(json.loads(text[i:j + 1]))
                except json.JSONDecodeError:
                    continue
                break
    for val in candidates:
        if isinstance(val, dict) and isinstance(val.get("insights"), list):
            return val["insights"]
        if isinstance(val, list):
            return val
    return []


# ── Memorie ─────────────────────────────────────────────────────────────────
def fetch_users():
    """Utenti su cui ha senso una review: persone e scope condivisi, non agenti."""
    try:
        rows = api_get("/v1/users/?active=true").get("results", [])
        users = [u["user_id"] for u in rows if u.get("kind") in ("human", "shared")]
        # SPEC §60: the work spaces too. Their insights are read in the space
        # by each member whose projects cover all the evidence (eri-brain-api).
        _spaces.load(ERI_BRAIN_API_URL)
        return users + [u["user_id"] for u in _spaces.work_users()]
    except (urllib.error.URLError, OSError, ValueError, KeyError) as e:
        # Nessun ripiego cablato su nomi di persone: sarebbe la stessa identità
        # nel sorgente che il progetto ha appena finito di togliersi di dosso.
        fallback = (os.getenv("BRAIN_DEFAULT_USER") or "").strip().lower()
        print(f"! registro utenti non raggiungibile ({e})")
        if not fallback:
            raise SystemExit("nessun utente su cui lavorare: imposta BRAIN_DEFAULT_USER")
        print(f"  ripiego su BRAIN_DEFAULT_USER={fallback}")
        return [fallback]


def fetch_memories(user):
    """Fatti personali dell'utente, i più recenti per primi."""
    rows = api_get(f"/v1/memories/?user_id={user}").get("results", [])
    out = []
    for m in rows:
        meta = m.get("metadata") or {}
        if meta.get("type") in SKIP_TYPES or meta.get("trust") == "untrusted" or SKIP_TAGS & set(meta.get("tags") or []):
            continue
        if meta.get("kind") == "belief":      # an inference is never evidence for another insight
            continue
        if not (m.get("id") and m.get("memory")):
            continue
        out.append(m)
    out.sort(key=lambda m: (m.get("updated_at") or m.get("created_at") or ""), reverse=True)
    return out[:MAX_MEMORIES]


def listing_of(mems):
    lines = []
    for i, m in enumerate(mems):
        meta = m.get("metadata") or {}
        when = meta.get("valid_from") or (m.get("created_at") or "")[:10]
        cat = meta.get("category") or ""
        tail = " · ".join(x for x in (when, cat) if x)
        lines.append(f"{i}. {' '.join(str(m.get('memory') or '').split())[:240]}"
                     + (f"   [{tail}]" if tail else ""))
    return "\n".join(lines)


# ── Scrittura ───────────────────────────────────────────────────────────────
def persist(user, insights):
    """Upsert delle segnalazioni vive + potatura di quelle che non lo sono più.

    Un solo `psql`, quindi una sola transazione implicita per utente: non esiste
    un istante in cui la card mostra le vecchie e le nuove insieme.
    """
    stmts = []
    for ins in insights:
        action = _s(ins["action_kind"]) if ins["action_kind"] else "NULL"
        stmts.append(
            "INSERT INTO brain_insights (id,user_id,type,insight_key,text,action_kind,"
            "action_payload,evidence_ids,generated_at,model) VALUES ("
            f"{_s(ins['id'])},{_s(ins['user_id'])},{_s(ins['type'])},{_s(ins['insight_key'])},"
            f"{_s(ins['text'])},{action},"
            f"{_s(json.dumps(ins['action_payload']))}::jsonb,{_arr(ins['evidence_ids'])},"
            f"{_s(ins['generated_at'])}::timestamptz,{_s(ins['model'])}) "
            "ON CONFLICT (user_id, insight_key) DO UPDATE SET "
            "text=EXCLUDED.text, type=EXCLUDED.type, action_kind=EXCLUDED.action_kind, "
            "action_payload=EXCLUDED.action_payload, evidence_ids=EXCLUDED.evidence_ids, "
            "generated_at=EXCLUDED.generated_at, model=EXCLUDED.model;")
    keys = [i["insight_key"] for i in insights]
    # La potatura NON tocca `insight_dismissals`: una segnalazione scartata e poi
    # sparita può tornare valida fra un mese, e in quel caso deve tornare
    # scartata — è l'intero motivo per cui l'id è derivato dal contenuto.
    stmts.append(f"DELETE FROM brain_insights WHERE user_id={_s(user)}"
                 + (f" AND insight_key <> ALL({_arr(keys)});" if keys else ";"))
    sql("\n".join(stmts))


# ── Reflect (SPEC 807 M5) ───────────────────────────────────────────────────
REFLECT_PROMPT = """You are reviewing the stored memories of '%(user)s' to propose AT MOST %(max)d BELIEFS: cautious inferences about this person that several memories point to together but that no single memory states (a habit, a preference, a recurring plan). Fewer is better; an empty list is the right answer unless the evidence is real.

Never write a belief about anybody else, never one about health, money amounts, identity documents or relationships. Never restate one memory as a belief.

Each numbered line is one memory. For each belief return:
  "i":          NUMBERS of the memories that support it (at least 2; never invent numbers)
  "subject":    stable snake_case key naming what the belief is about (the same every night for the same belief)
  "text":       one sentence, max 200 characters, in the language of the memories, phrased as an inference ("probably", "tends to")
  "about":      "owner" (anything else is dropped)
  "contradicts": optional array of NUMBERS of memories that argue against it

EXISTING BELIEFS (keep the same subject if you still hold one):
%(existing)s

Return JSON only: {"beliefs": [ ... ]}

MEMORIES:
%(listing)s
"""


def api_send(method, path, body=None, timeout=60):
    req = urllib.request.Request(f"{ERI_BRAIN_API_URL}{path}", method=method, headers={"Content-Type": "application/json"},
                                 data=json.dumps(body).encode() if body is not None else None)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read()
    return json.loads(raw) if raw else {}


def parse_beliefs(text):
    text = (text or "").strip()
    for i in reversed([k for k, ch in enumerate(text) if ch == "{"][-40:]):
        for j in reversed([k for k, ch in enumerate(text) if ch == "}" and k > i][:40]):
            try:
                val = json.loads(text[i:j + 1])
            except json.JSONDecodeError:
                continue
            if isinstance(val, dict) and isinstance(val.get("beliefs"), list):
                return val["beliefs"]
            break
    return []


def reflect_user(user, mems, calls_left):
    """Plan (and, unless dry run, apply) tonight's belief changes for one person. Returns the plan or None."""
    if calls_left <= 0 or len(mems) < MIN_MEMORIES:
        return None
    existing = api_get(f"/v1/beliefs?user_id={user}").get("items", [])
    tomb = {i.get("belief_key") for i in api_get(f"/v1/beliefs?user_id={user}&state=rejected").get("items", [])}
    recent = mems[:REFLECT_RECENT]
    ids = [m["id"] for m in recent]
    listing = listing_of(recent)
    raw = llm(REFLECT_PROMPT % {"user": _spaces.name_of(user), "max": REFLECT_MAX_NEW, "listing": listing,
                                "existing": "\n".join(f"- {e['belief_key']}: {e['text']}" for e in existing) or "(none)"})
    proposals = []
    for it in parse_beliefs(raw):
        idx = [i for i in (it.get("i") or []) if isinstance(i, int) and 0 <= i < len(recent)]
        b = _beliefs.build_belief(it.get("subject"), it.get("text"), [ids[i] for i in idx], ids,
                                  about=it.get("about", "owner"), tombstones=tomb)
        if b and len(b["evidence_ids"]) >= 2:
            b["contra"] = len([i for i in (it.get("contradicts") or []) if isinstance(i, int) and 0 <= i < len(recent)])
            proposals.append(b)
    live = [m["id"] for m in mems]
    plan = _beliefs.plan(existing, proposals, live, tomb, max_new=REFLECT_MAX_NEW)
    print(f"  {user}: reflect → {len(plan['create'])} new, {len(plan['update'])} updated, {len(plan['delete'])} removed")
    if DRY_RUN:
        return plan
    for c in plan["create"]:
        api_send("POST", "/v1/memories/", {"messages": [{"role": "user", "content": c["text"]}], "user_id": user,
                                           "infer": False, "metadata": _beliefs.metadata(c)})
    for u in plan["update"]:
        patch = {"confidence": u["confidence"], "evidence_ids": u["evidence_ids"], "updated_by": _beliefs.UPDATED_BY}
        sql(f"UPDATE mem0_memories SET payload = payload || {_s(json.dumps(patch))}::jsonb WHERE id::text={_s(u['id'])};")
    for mid in plan["delete"]:
        api_send("DELETE", f"/v1/memories/{mid}")
    return plan


# ── Main ────────────────────────────────────────────────────────────────────
def run_user(user, now):
    mems = fetch_memories(user)
    if len(mems) < MIN_MEMORIES:
        print(f"  {user}: {len(mems)} memorie, sotto la soglia di {MIN_MEMORIES} — saltato")
        return None
    prompt = PROMPT % {"user": _spaces.name_of(user), "max": MAX_PER_USER,
                       "kind": "work" if _spaces.is_work(user) else "personal",
                       "listing": listing_of(mems)}
    raw = llm(prompt)
    items = parse_items(raw)
    insights = from_llm_items(items, [m["id"] for m in mems], user,
                              model=LLM_MODEL, generated_at=now)[:MAX_PER_USER]
    scartati = len(items) - len(insights)
    print(f"  {user}: {len(mems)} memorie → {len(items)} proposte, "
          f"{len(insights)} valide" + (f", {scartati} scartate" if scartati > 0 else ""))
    for ins in insights:
        print(f"    · [{ins['type']}] {ins['insight_key']}: {_spaces.redact(user, ins['text'])}")
        print(f"      prove: {', '.join(e[:8] for e in ins['evidence_ids'])}")
    return insights


def main():
    now = datetime.now(timezone.utc).isoformat()
    if not ENABLED:
        if not DRY_RUN:
            print("BRAIN_INSIGHTS_ENABLED non è attiva: niente da fare.")
            print("Per provare la generazione senza scrivere: DRY_RUN=1 python3 insights.py")
            return 0
        print("! BRAIN_INSIGHTS_ENABLED è spenta: questa è una prova a vuoto, "
              "non verrà scritto niente e la card in home resterà com'è.")  # prompt-lang:allow (operator console message)
    if DRY_RUN:
        print("DRY RUN — nessuna scrittura\n")

    users = fetch_users()
    saltati, scritti = [], 0
    reflect_calls = REFLECT_MAX_LLM_CALLS
    for user in users:
        try:
            with _spaces.acting_in(user):          # SPEC §60: a work scope inside its space
                insights = run_user(user, now)
        except (urllib.error.URLError, OSError, ValueError, KeyError) as e:
            # Il caso da non trattare come un errore fatale: LLM giù, eri-brain-api
            # in riavvio, timeout. L'utente si salta, le sue segnalazioni di ieri
            # restano dove sono, e il giro di domani riproverà.
            print(f"  {user}: saltato — {type(e).__name__}: {e}")
            saltati.append(user)
            continue
        if _beliefs.reflect_enabled() and reflect_calls > 0:
            try:
                with _spaces.acting_in(user):
                    reflect_user(user, fetch_memories(user), reflect_calls)
                reflect_calls -= 1
            except (urllib.error.URLError, OSError, ValueError, KeyError, subprocess.CalledProcessError) as e:
                print(f"  {user}: reflect saltato — {type(e).__name__}: {e}")
        if insights is None:
            continue
        if DRY_RUN or not ENABLED:
            continue
        ensure_schema()
        persist(user, insights)
        scritti += len(insights)

    print(f"\n{len(users) - len(saltati)}/{len(users)} utenti esaminati, "
          f"{scritti} insight scritti" + (" (dry run)" if DRY_RUN else ""))
    if saltati:
        print(f"saltati per irraggiungibilità: {', '.join(saltati)} — "
              "le segnalazioni esistenti non sono state toccate")
    return 0


if __name__ == "__main__":
    sys.exit(main())
