#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Nightly consolidation — the brain's 'sleep' phase.

Reads yesterday's journal entries and coding sessions, asks the LLM to
extract the few facts that remain true beyond the day, and stores them as
memories with infer=True (mem0's own ADD/UPDATE logic dedupes and resolves
contradictions against what's already stored). Writes a #consolidation
journal entry reporting what was added/updated so it stays auditable.

DRY_RUN=1 prints the extracted facts and writes nothing.

STARVATION ALARM. A run that finds 0 input entries (no journal entry and no
coding session yesterday, in any human/shared scope) is green and empty: it
once ran like that for 14 days with nobody noticing. The count of consecutive
empty days is kept in CONSOLIDATE_STATE_FILE (default `.consolidate-empty.json`
next to this script; one increment per calendar day, reset by any run with
input, never touched in DRY_RUN). When it exceeds CONSOLIDATE_EMPTY_ALARM_DAYS
(default 7) the job notifies and EXITS 1, which the cron's `ntfy-run` wrapper
(and the pushgateway `cron_exit_code`) turn into the visible alert; it repeats
daily until input flows again.
"""
import json, os, subprocess, sys, urllib.request
from datetime import date, datetime, timedelta, timezone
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
SKIP_TAGS = {"digest", "hygiene", "consolidation", "supersession", "archived-memory"}

def fetch_users():
    """Active users from the registry (list of dicts with user_id/kind/display_name/persona_prompt),
    plus the work spaces' scopes (`kind: work`, SPEC §60)."""
    rows = api_get("/v1/users/?active=true").get("results", [])
    _spaces.load(ERI_BRAIN_API_URL)
    return rows + _spaces.work_users()
DRY_RUN  = os.getenv("DRY_RUN", "") not in ("", "0")
EMPTY_ALARM_DAYS = int(os.getenv("CONSOLIDATE_EMPTY_ALARM_DAYS", "7"))
STATE_FILE = os.getenv("CONSOLIDATE_STATE_FILE",
                       os.path.join(os.path.dirname(os.path.abspath(__file__)), ".consolidate-empty.json"))
_input_entries = {"n": 0}      # journal entries + sessions read this run (human/shared scopes)


def _load_state():
    try:
        with open(STATE_FILE) as fh:
            st = json.load(fh)
        return {"consecutive_empty": max(0, int(st.get("consecutive_empty", 0))),
                "last_date": str(st.get("last_date", ""))}
    except (OSError, ValueError, TypeError, AttributeError):
        return {"consecutive_empty": 0, "last_date": ""}     # missing or corrupt: start over


def record_run(inputs, today=None):
    """Update the starvation counter; returns the consecutive empty days.
    One increment per calendar day (a manual re-run does not count twice)."""
    today = today or date.today().isoformat()
    st = _load_state()
    if inputs > 0:
        st = {"consecutive_empty": 0, "last_date": today}
    elif st["last_date"] != today:
        st = {"consecutive_empty": st["consecutive_empty"] + 1, "last_date": today}
    tmp = STATE_FILE + ".tmp"
    try:
        with open(tmp, "w") as fh:
            json.dump(st, fh)
        os.replace(tmp, STATE_FILE)
    except OSError as e:
        print(f"starvation state not saved ({type(e).__name__})")
    return st["consecutive_empty"]


def check_starvation():
    """Returns 1 (and notifies) when the nightly input has been empty for more
    than EMPTY_ALARM_DAYS consecutive days, else 0."""
    if DRY_RUN:
        return 0
    days = record_run(_input_entries["n"])
    if days <= EMPTY_ALARM_DAYS:
        return 0
    msg = f"consolidation got 0 input entries for {days} consecutive days (alarm after {EMPTY_ALARM_DAYS})"
    print("ALARM: " + msg)
    subprocess.run(["/usr/local/emhttp/webGui/scripts/notify",
                    "-s", "ERI — consolidation starved", "-d", msg, "-i", "warning"], check=False)
    return 1


def api_get(path):
    with urllib.request.urlopen(f"{ERI_BRAIN_API_URL}{path}", timeout=30) as r:
        return json.load(r)


def api_post(path, payload, timeout=120):
    req = urllib.request.Request(f"{ERI_BRAIN_API_URL}{path}", method="POST",
        headers={"Content-Type": "application/json"},
        data=json.dumps(payload).encode())
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def llm(prompt, max_tokens=12000):
    # gemma-4-26B is a reasoning model: it can spend thousands of tokens in
    # reasoning_content before emitting content, so the budget must be large.
    req = urllib.request.Request(LLM_URL, method="POST",
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {LLM_KEY}"},
        data=json.dumps({"model": _secrets.llm_model(), "max_tokens": max_tokens, "temperature": 0.1,
                         "messages": [{"role": "user", "content": prompt}]}).encode())
    with urllib.request.urlopen(req, timeout=300) as r:
        msg = json.load(r)["choices"][0]["message"]
    return msg.get("content") or msg.get("reasoning_content") or ""


def _last_json_array(text):
    """Find the last parseable JSON array of objects in the text — reasoning
    models surround (or bury) the answer in prose, so a greedy regex fails."""
    opens = [i for i, ch in enumerate(text) if ch == "["]
    closes = [i for i, ch in enumerate(text) if ch == "]"]
    for i in reversed(opens[-40:]):
        for j in reversed([c for c in closes if c > i][:40]):
            try:
                val = json.loads(text[i:j + 1])
            except json.JSONDecodeError:
                continue
            # A NON-empty array: scanning from the end, the first parseable
            # array of a well-formed answer can be an item's own empty list
            # ("tags": []), which used to win and drop every fact (found by
            # the SPEC 60 tests). An answer that is just [] still means none.
            if isinstance(val, list) and val and all(isinstance(x, dict) for x in val):
                return val
    return None


def parse_facts(text):
    """The model must answer with a JSON array; tolerate prose around it."""
    items = _last_json_array(text)
    if items is None:
        return []
    facts = []
    for it in items:
        if isinstance(it, dict) and (it.get("fact") or "").strip():
            facts.append({
                "fact": it["fact"].strip(),
                "category": (it.get("category") or "").strip().lower(),
                "tags": [t.strip().lower() for t in (it.get("tags") or []) if isinstance(t, str)][:5],
            })
    return facts[:8]


def yesterdays_material(user):
    y = (date.today() - timedelta(days=1)).isoformat()
    journal = api_get(f"/v1/journal/?user_id={user}&date_from={y}&date_to={y}&limit=30").get("results", [])
    journal = [e for e in journal
               if not SKIP_TAGS.intersection((e.get("metadata") or {}).get("tags") or [])]
    cutoff = datetime.now(timezone.utc) - timedelta(hours=26)
    sessions = []
    for s in api_get(f"/v1/sessions/?user_id={user}&limit=10").get("results", []):
        try:
            if datetime.fromisoformat(s.get("created_at", "")) >= cutoff:
                sessions.append(s)
        except ValueError:
            pass
    return journal, sessions


def consolidate_user(u):
    """One scope; a work scope inside its space (SPEC §60)."""
    with _spaces.acting_in(u["user_id"]):
        return _consolidate_user(u)


def _consolidate_user(u):
    user, kind = u["user_id"], u.get("kind", "human")
    persona = (u.get("persona_prompt") or "").strip()
    journal, sessions = yesterdays_material(user)
    if kind in ("human", "shared"):      # agent/work briefings must not mask a personal starvation
        _input_entries["n"] += len(journal) + len(sessions)
    if not journal and not sessions:
        return None
    j_lines = "\n".join(f"- {e.get('memory','')}" for e in journal)[:6000]
    s_lines = "\n\n".join(s.get("memory", "")[:1200] for s in sessions)[:6000]
    y = (date.today() - timedelta(days=1)).isoformat()
    source_ref = {"type": "consolidation", "date": y,
                  "journal_ids": [e["id"] for e in journal if e.get("id")],
                  "session_ids": [s["id"] for s in sessions if s.get("id")]}

    if kind == "work":
        # a work space (SPEC §60): the team's shared work memory, never a
        # person's life — and nothing of it leaves the space.
        prompt = (
            f"You consolidate the shared work memory of the work space "
            f"'{_spaces.name_of(user)}'. Below is what was logged there on {y}: journal "
            "entries and coding-session logs of its projects.\n"
            "Extract ONLY durable work facts — still true and useful in a month: "
            "decisions taken, agreements, deadlines, milestones reached, who is "
            "responsible for what, changes to how the work is done. EXCLUDE: routine "
            "activity, transient states, anything about people's private lives, and "
            "anything purely about the flow of a coding session (the log exists).\n"
            "Answer with ONLY a JSON array (no markdown), each item: "
            '{"fact": "<one sentence, third person>", "category": "work|coding", '
            '"tags": ["..."]}. Empty array [] if nothing qualifies.\n\n'
            f"JOURNAL:\n{j_lines or '(none)'}\n\nCODING SESSIONS:\n{s_lines or '(none)'}"
        )
    elif kind == "agent":
        # agent scope: its journal is infra briefings, not a person's day —
        # extract durable infra facts, not life changes.
        who = persona or f"'{user}', an AI agent"
        prompt = (
            f"You consolidate the operational memory of '{user}' — {who}. "
            f"Below is what was logged on {y}: infrastructure "
            "briefings and session logs.\n"
            "Extract ONLY durable infrastructure facts — things still true and "
            "useful in a month: config changes, incidents and their resolution, "
            "architectural decisions, services added/removed/upgraded. EXCLUDE "
            "transient state: uptime, daily metrics, alerts that cleared, "
            "routine checks that passed.\n"
            "Answer with ONLY a JSON array (no markdown), each item: "
            '{"fact": "<one sentence>", "category": "homelab", '
            '"tags": ["..."]}. Empty array [] if nothing qualifies.\n\n'
            f"JOURNAL:\n{j_lines or '(none)'}\n\nSESSIONS:\n{s_lines or '(none)'}"
        )
    else:
        prompt = (
            f"You consolidate a personal knowledge base. Below is what happened to "
            f"'{user}' on {y}: journal entries and coding-session logs.\n"
            "Extract ONLY durable facts — things that will still be true and useful "
            "in a month: decisions taken, things bought/signed/changed, new "
            "preferences, life changes (jobs, health, home, projects reaching a "
            "milestone). EXCLUDE: routine activity, transient states, anything "
            "purely about the flow of a coding session (the session log already "
            "exists), and anything already implied by the entries being journaled.\n"
            "Answer with ONLY a JSON array (no markdown), each item: "
            '{"fact": "<one sentence, third person>", '
            '"category": "personal|finance|health|homelab|work|travel|coding", '
            '"tags": ["..."]}. Empty array [] if nothing qualifies.\n\n'
            f"JOURNAL:\n{j_lines or '(none)'}\n\nCODING SESSIONS:\n{s_lines or '(none)'}"
        )
    facts = parse_facts(llm(prompt))
    if not facts:
        return {"user": user, "added": [], "updated": []}

    added, updated = [], []
    for f in facts:
        if kind == "agent":
            f["category"] = "homelab"
        if kind == "work" and f["category"] not in ("work", "coding"):
            f["category"] = "work"
        if DRY_RUN:
            print(f"[dry-run] {user}: {_spaces.redact(user, f['fact'])}  ({f['category']})")
            continue
        res = api_post("/v1/memories/", {
            "messages": [{"role": "user", "content": f["fact"]}],
            "user_id": user, "infer": True,
            "category": f["category"] or None, "tags": f["tags"],
            "metadata": {"source_ui": "consolidation", "source_ref": source_ref}})
        for ev in res.get("results", []):
            if ev.get("event") == "ADD":
                added.append(ev.get("memory", f["fact"]))
            elif ev.get("event") == "UPDATE":
                updated.append(ev.get("memory", f["fact"]))
    return {"user": user, "added": added, "updated": updated}


def digest_journal(user):
    """Narrative rollup of yesterday's journal — a searchable 'what was my day
    like on X' (summary + mood + themes), complementing the per-audio-entry
    analysis and the durable-fact extraction above. Tagged 'journal-digest'
    (and 'digest' so it isn't re-consolidated)."""
    y = (date.today() - timedelta(days=1)).isoformat()
    journal = api_get(f"/v1/journal/?user_id={user}&date_from={y}&date_to={y}&limit=30").get("results", [])
    journal = [e for e in journal
               if not SKIP_TAGS.intersection((e.get("metadata") or {}).get("tags") or [])]
    if len(journal) < 1:
        return
    j_lines = "\n".join(f"- {e.get('memory','')}" for e in journal)[:6000]
    prompt = (
        f"Summarise {user}'s day ({y}) from these journal entries. Answer with "
        'ONLY a JSON array of one object (no markdown): '
        '[{"summary":"2-3 sentence recap in the third person","mood":"one word",'
        '"themes":["short","keywords"]}].\n\n' + j_lines
    )
    arr = _last_json_array(llm(prompt)) or []
    if not arr:
        return
    o = arr[0]
    summary = (o.get("summary") or "").strip()
    if not summary:
        return
    mood = (o.get("mood") or "").strip().lower()
    themes = [t.strip().lower() for t in (o.get("themes") or []) if isinstance(t, str)][:5]
    if DRY_RUN:
        print(f"[dry-run] digest {user} {y}: {summary} (mood: {mood}; {themes})")
        return
    text = f"Day digest {y}: {summary}" + (f" (mood: {mood})" if mood else "")
    tags = ["digest", "journal-digest"] + ([mood] if mood else []) + themes
    api_post("/v1/journal/", {"text": text, "date": y, "tags": tags,
                              "user_id": user, "source_ui": "cron"}, timeout=30)


def main():
    _input_entries["n"] = 0
    rc = _run()
    return check_starvation() or rc


def _run():
    users = fetch_users()
    for u in users:
        if u.get("kind") != "human" and u.get("kind") != "shared":
            continue  # agent briefings need no narrative day digest
        try:
            digest_journal(u["user_id"])
        except Exception as e:
            print(f"digest {u['user_id']} failed: {e}")
    reports = [r for r in (consolidate_user(u) for u in users) if r]
    if DRY_RUN or not reports:
        return
    # SPEC §60: a work space's facts are reported in ITS journal only — never in
    # the owner's personal journal, never in the host's notifications.
    for r in [r for r in reports if _spaces.is_work(r["user"])]:
        lines = [f"+ {m}" for m in r["added"]] + [f"~ {m}" for m in r["updated"]]
        if lines:
            with _spaces.acting_in(r["user"]):
                api_post("/v1/journal/", {"text": ("Consolidation:\n" + "\n".join(lines))[:2400],
                                          "tags": ["consolidation"], "user_id": r["user"],
                                          "source_ui": "cron"}, timeout=30)
    reports = [r for r in reports if not _spaces.is_work(r["user"])]
    total = sum(len(r["added"]) + len(r["updated"]) for r in reports)
    if total == 0:
        return
    lines = []
    for r in reports:
        for m in r["added"]:   lines.append(f"+ [{r['user']}] {m}")
        for m in r["updated"]: lines.append(f"~ [{r['user']}] {m}")
    report = "Consolidation:\n" + "\n".join(lines)[:2200]
    api_post("/v1/journal/", {"text": report, "tags": ["consolidation"],
                              "user_id": _secrets.owner(), "source_ui": "cron"}, timeout=30)
    subprocess.run(["/usr/local/emhttp/webGui/scripts/notify",
                    "-s", f"{_secrets.mail_prefix()} — consolidation",
                    "-d", f"{total} fatti consolidati dalla giornata di ieri",
                    "-i", "normal"], check=False)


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
        _rc = main() or 0           # 1 = starvation alarm (see the module docstring)
    finally:
        _cron_push("second_brain_consolidate", _rc, _t0)
    sys.exit(_rc)
