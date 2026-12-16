#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Monthly memory hygiene: LLM reviews all personal memories for duplicates,
contradictions and stale facts. Writes a report as a journal entry (tagged
'hygiene') and notifies via Unraid. The review never deletes anything by
itself — the human decides in the dashboard.

Decay-to-archive (Vestige-inspired, reversible forgetting): memories older
than ARCHIVE_MONTHS that the LLM judges clearly time-bound/obsolete (past
events, temporary states — NEVER timeless personal facts) are SOFT-ARCHIVED:
the memory stays (text, embedding, trail) and only gets the tag `archived`
plus `archived_at` / `archived_reason` (POST /v1/memories/<id>/archive).
Search, ask, the lists and «Da rivedere» ignore it exactly like a
`superseded` one. NOTHING is ever deleted by this job.

Modes (the report only ever carries counts and ids, never memory text):
  default            REPORT ONLY. Writes a 'hygiene' journal entry with how
                     many memories it WOULD archive and their ids. Archives
                     nothing. This is what the monthly cron does until the
                     owner opts in.
  HYGIENE_ARCHIVE=1  really archives (at most MAX_ARCHIVE per run, all scopes
                     together, default 10), and reports what it archived.
  DRY_RUN=1          prints counts/ids and writes NOTHING (no journal, no
                     notification); wins over HYGIENE_ARCHIVE.

Undo (an archived memory is never lost):
  * list:      GET  /v1/memories/archived?user_id=<scope>
  * unarchive: POST /v1/memories/<id>/unarchive   (eri-brain-api; removes the tag and
               stamps `unarchived_at`, which keeps the decay pass from archiving
               it again)
  * or: python3 memory-hygiene.py --unarchive <memory-id> [<memory-id> ...]
"""
import json, os, subprocess, sys, urllib.request
from datetime import date, datetime, timezone
import _secrets
import _spaces

LLM_KEY = _secrets.llm_key()

ERI_BRAIN_API_URL = "http://localhost:8050"

# Second Brain REST auth: transparently add the bearer token (from
# cron-tokens.env) to every request aimed at eri-brain-api. LLM calls keep
# their own Authorization header.
def _load_rest_token():
    try:
        for line in open(_secrets.ENV_FILE):
            if line.startswith("BRAIN_REST_TOKEN="):
                return line.split("=", 1)[1].strip()
    except OSError:
        pass
    return ""

class _BrainAuth(urllib.request.BaseHandler):
    _tok = _load_rest_token()
    def http_request(self, req):
        if self._tok and req.full_url.startswith(ERI_BRAIN_API_URL) and not req.has_header("Authorization"):
            req.add_header("Authorization", f"Bearer {self._tok}")
        if req.full_url.startswith(ERI_BRAIN_API_URL):
            # SPEC §60: inside _spaces.acting_in(<work scope>) every request
            # carries that space's header; outside it, nothing changes.
            for k, v in _spaces.header().items():
                req.add_header(k, v)
        return req
urllib.request.install_opener(urllib.request.build_opener(_BrainAuth))

LLM_URL  = _secrets.llm_chat_url()

def fetch_human_users():
    """Hygiene audits personal facts: humans + shared scopes, not agents."""
    try:
        with urllib.request.urlopen(f"{ERI_BRAIN_API_URL}/v1/users/?active=true", timeout=15) as r:
            rows = json.load(r).get("results", [])
        users = [u["user_id"] for u in rows if u.get("kind") in ("human", "shared")]
    except Exception:
        users = [_secrets.owner()]
    _spaces.load(ERI_BRAIN_API_URL)
    return users + [u["user_id"] for u in _spaces.work_users()]      # SPEC §60
DRY_RUN        = os.getenv("DRY_RUN", "") not in ("", "0")
ARCHIVE_MONTHS = int(os.getenv("ARCHIVE_MONTHS", "6"))
MAX_ARCHIVE    = int(os.getenv("MAX_ARCHIVE", "10"))      # per run, all scopes together
HYGIENE_ARCHIVE = os.getenv("HYGIENE_ARCHIVE", "") == "1"  # opt-in: without it, report only
_RETIRED       = {"archived", "superseded"}               # already out of the active store
_left          = {"n": MAX_ARCHIVE}                       # archive budget of the current run
KEEP_TAGS      = {"l2-scenario", "l3-persona"}   # synthesized layers, never archived

def llm(prompt, max_tokens=12000):
    req = urllib.request.Request(LLM_URL, method="POST",
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {LLM_KEY}"},
        data=json.dumps({"model": _secrets.llm_model(), "max_tokens": max_tokens, "temperature": 0.1,
                         "messages": [{"role": "user", "content": prompt}]}).encode())
    with urllib.request.urlopen(req, timeout=240) as r:
        msg = json.load(r)["choices"][0]["message"]
    return msg.get("content") or msg.get("reasoning_content") or ""

def review(user):
    with urllib.request.urlopen(f"{ERI_BRAIN_API_URL}/v1/memories/?user_id={user}", timeout=30) as r:
        mems = json.load(r).get("results", [])
    mems = [m for m in mems if (m.get("metadata") or {}).get("type") not in ("coding_session", "coding_lesson", "journal")
            and (m.get("metadata") or {}).get("trust") != "untrusted"
            # synthesized layers (hierarchy.py) intentionally overlap the atoms they summarize
            and not ({"l2-scenario", "l3-persona"} & set((m.get("metadata") or {}).get("tags") or []))]
    if len(mems) < 5:
        return ""
    listing = "\n".join(f"[{(m.get('id') or '')[:8]}] {m.get('memory','')}" for m in mems)[:14000]
    prompt = (
        f"You are auditing the {'work' if _spaces.is_work(user) else 'personal'} memory store of "
        f"'{_spaces.name_of(user)}'. Each line is one memory "
        "with its id. Report ONLY real problems, plain text, max 15 lines:\n"
        "- DUPLICATE: ids that state the same fact\n"
        "- CONTRADICTION: ids that conflict (which is likely current?)\n"
        "- STALE: facts that look outdated\n"
        "If the store is clean, reply exactly: CLEAN\n\n"
        f"{listing}\n\nReport:"
    )
    report = llm(prompt).strip()
    if not report or report.upper().startswith("CLEAN"):
        return ""
    return _keep_verdicts(report)


# Prefissi che definiscono una riga di referto. Tutto il resto e' rumore.
VERDETTI = ("DUPLICATE:", "CONTRADICTION:", "STALE:")


def _keep_verdicts(report: str) -> str:
    """Tiene solo le righe di referto vere, scarta tutto il resto.

    Perche' esiste, 2026-09-01: `llm()` ripiega su `reasoning_content` quando
    `content` e' vuoto — accorgimento giusto per i modelli di ragionamento, ma
    quando scatta riversa nel journal il ragionamento GREZZO del modello come
    se fosse il referto. Successo davvero per lo scope `family`: 4.000 battute
    di "Let's assume current date maybe 2026? ... Need output plain text max 15
    lines. Could be: ... Let's think." salvate nel diario come rapporto di
    igiene. La conclusione utile c'era — una riga su settanta — ma sepolta.

    Il difetto costoso non e' il rapporto sbagliato: e' che SEMBRAVA un
    rapporto. `status` era a posto, il journal aveva la sua voce del mese, e
    nessun controllo si sarebbe accorto di nulla. Rilanciata a mano, la stessa
    revisione ha prodotto 29 caratteri corretti: la sostanza era giusta, era
    rotta la forma.

    Meglio nessun rapporto che un rapporto finto: se non sopravvive nessuna
    riga di verdetto si torna stringa vuota, e `main()` salta la scrittura nel
    journal invece di archiviare rumore.
    """
    visti, righe = set(), []
    for riga in report.splitlines():
        riga = riga.strip()
        if not riga.upper().startswith(VERDETTI):
            continue
        # il modello che rimugina ripete la stessa conclusione piu' volte
        if riga in visti:
            continue
        visti.add(riga)
        righe.append(riga)
    return "\n".join(righe)[:2500]

def _age_days(m) -> float:
    ts = m.get("updated_at") or m.get("created_at") or ""
    try:
        dt = datetime.fromisoformat(ts)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return (datetime.now(timezone.utc) - dt).total_seconds() / 86400
    except (ValueError, TypeError):
        return 0.0


def _post(path, payload=None):
    urllib.request.urlopen(urllib.request.Request(
        f"{ERI_BRAIN_API_URL}{path}", method="POST", headers={"Content-Type": "application/json"},
        data=json.dumps(payload or {}).encode()), timeout=30)


def archive_pass(user):
    """Soft-archive clearly-obsolete old memories (reversible, never deletes).

    Returns (ids, applied): the ids picked within the per-run budget, and
    whether they were really archived (HYGIENE_ARCHIVE=1 and not DRY_RUN)."""
    if _left["n"] <= 0:
        return [], False
    with urllib.request.urlopen(f"{ERI_BRAIN_API_URL}/v1/memories/?user_id={user}", timeout=30) as r:
        mems = json.load(r).get("results", [])
    cutoff = ARCHIVE_MONTHS * 30
    cands = {}
    for m in mems:
        meta = m.get("metadata") or {}
        if meta.get("type") in ("coding_session", "coding_lesson", "journal") or meta.get("trust") == "untrusted":
            continue
        tags = set(meta.get("tags") or [])
        if (KEEP_TAGS | _RETIRED) & tags:
            continue
        if meta.get("unarchived_at"):      # restored by a person: never again
            continue
        if _age_days(m) < cutoff:
            continue
        cands[(m.get("id") or "")[:8]] = m
    if not cands:
        return [], False
    listing = "\n".join(f"[{k}] {m.get('memory','')}" for k, m in cands.items())[:12000]
    verdict = llm(
        f"These {'work' if _spaces.is_work(user) else 'personal'} memories of "
        f"'{_spaces.name_of(user)}' are all older than {ARCHIVE_MONTHS} months. "
        "List the ids (one per line, id only) of those that are CLEARLY time-bound and now "
        "obsolete: past one-off events, temporary states, superseded configurations. "
        "NEVER list timeless facts (identity, relationships, addresses, health conditions, "
        "preferences, recurring dates). When in doubt, keep. If none, reply exactly: NONE\n\n"
        f"{listing}\n\nObsolete ids:").strip()
    if not verdict or verdict.upper().startswith("NONE"):
        return [], False
    picked = []
    for l in verdict.splitlines():
        k = l.strip().strip("[]")
        if k in cands and cands[k].get("id") not in picked:
            picked.append(cands[k].get("id"))
    picked = picked[:_left["n"]]
    applied = HYGIENE_ARCHIVE and not DRY_RUN
    done = []
    for mid in picked:
        if applied:
            try:
                _post(f"/v1/memories/{mid}/archive", {"reason": f"decay-{ARCHIVE_MONTHS}m"})
            except Exception as e:             # old eri-brain-api without the route, etc.
                print(f"{user}: archive of {mid} failed ({type(e).__name__}): stopping this scope")
                break
        done.append(mid)
        _left["n"] -= 1
    return done, applied


def unarchive(ids):
    """Restore archived memories by id (see the module docstring)."""
    for mid in ids:
        try:
            _post(f"/v1/memories/{mid}/unarchive")
            print(f"unarchived {mid}")
        except Exception as e:
            print(f"unarchive {mid} failed ({type(e).__name__})")


def main():
    today = date.today().isoformat()
    _left["n"] = MAX_ARCHIVE
    for user in fetch_human_users():
        # SPEC §60: a work scope inside its space; its report stays in its journal
        with _spaces.acting_in(user):
            hygiene_one(user, today)


def hygiene_one(user, today):
    try:
        ids, applied = archive_pass(user)
        if ids:
            verb = "archived" if applied else "would archive"
            line = f"{verb} {len(ids)} obsolete memories: " + ", ".join(ids)
            print(f"{user}: {line}")
            if not DRY_RUN:
                note = (line if applied else
                        line + " (report only: set HYGIENE_ARCHIVE=1 to apply)")
                _post("/v1/journal/", {"text": f"Memory hygiene decay: {note}", "tags": ["hygiene"],
                                       "user_id": user, "source_ui": "hygiene-cron"})
                if not _spaces.is_work(user):      # counts only: never ids or text on the host
                    subprocess.run(["/usr/local/emhttp/webGui/scripts/notify",
                                    "-s", f"ERI — memory hygiene decay ({user}, {today})",
                                    "-d", f"{len(ids)} memories " + ("archived" if applied else
                                          "would be archived (report only, HYGIENE_ARCHIVE=1 to apply)"),
                                    "-i", "normal"], check=False)
    except Exception as e:
        print(f"{user}: archive pass failed: {type(e).__name__}")
    try:
        report = review(user)
    except Exception:
        return
    if not report:
        return
    if DRY_RUN:
        print(f"{user}: review has {len(report.splitlines())} findings (dry-run: nothing written)")
        return
    body = json.dumps({"text": f"Memory hygiene report:\n{report}",
                       "tags": ["hygiene"], "user_id": user, "source_ui": "cron"}).encode()
    req = urllib.request.Request(f"{ERI_BRAIN_API_URL}/v1/journal/", method="POST",
        headers={"Content-Type": "application/json"}, data=body)
    urllib.request.urlopen(req, timeout=30)
    if _spaces.is_work(user):
        return          # the report names a space's memories: not for the host's notifications
    subprocess.run(["/usr/local/emhttp/webGui/scripts/notify",
                    "-s", f"{_secrets.mail_prefix()} — memory hygiene ({user}, {today})",
                    "-d", report[:600], "-i", "normal"], check=False)

def _cron_push(job: str, rc: int, t0: int) -> None:
    import time as _t
    try:
        now = int(_t.time()); dur = now - t0; pg = "http://127.0.0.1:9091"
        urllib.request.urlopen(urllib.request.Request(
            f"{pg}/metrics/job/{os.getenv('CRON_METRICS_JOB', 'cron_eri')}/instance/{job}",
            data=f"cron_exit_code {rc}\ncron_duration_seconds {dur}\ncron_last_run_timestamp {now}\n".encode(),
            method="POST"), timeout=5)
        if rc == 0:
            urllib.request.urlopen(urllib.request.Request(
                f"{pg}/metrics/job/{os.getenv('CRON_METRICS_JOB', 'cron_eri')}_ok/instance/{job}",
                data=f"cron_last_success_timestamp {now}\n".encode(), method="POST"), timeout=5)
    except Exception:
        pass

if __name__ == "__main__":
    import time as _time; _t0 = int(_time.time()); _rc = 1
    try:
        if "--unarchive" in sys.argv:
            unarchive([a for a in sys.argv[1:] if a != "--unarchive"])
        else:
            main()
        _rc = 0
    finally:
        _cron_push("second_brain_hygiene", _rc, _t0)
