#!/usr/bin/env python3
"""Weekly memory hierarchy — L2 scenarios + L3 persona.

L1 = the atomic memories mem0 already stores. This script adds two synthesized
layers on top, stored as ordinary (infer=False) memories so ask_brain and every
client retrieves them like anything else:

  L2 "scenario"  — one living summary per (user, category) with >=4 memories,
                   tagged l2-scenario. Answers mid-altitude questions
                   ("how are our finances", "state of the homelab") that
                   match scattered atoms poorly.
  L3 "persona"   — one living profile per user, synthesized from the L2s,
                   tagged l3-persona. Gives any client instant orientation in
                   a single hit, and feeds the Hermes AGENTS.md sync.

Upserts in place (PATCH by id) so there is always exactly one L2 per
(user, category) and one L3 per user. DRY_RUN=1 prints, writes nothing.
"""
import json, os, urllib.request
from datetime import date
import _secrets
import _spaces

MEM0_API = "http://localhost:8050"

# Second Brain REST auth: transparently add the bearer token (from
# cron-tokens.env) to every request aimed at mem0-api.
def _load_rest_token():
    try:
        for line in open(os.environ.get("BRAIN_ENV_FILE", "/etc/second-brain/cron-tokens.env")):
            if line.startswith("BRAIN_REST_TOKEN="):
                return line.split("=", 1)[1].strip()
    except OSError:
        pass
    return ""

class _BrainAuth(urllib.request.BaseHandler):
    _tok = _load_rest_token()
    def http_request(self, req):
        if self._tok and req.full_url.startswith(MEM0_API) and not req.has_header("Authorization"):
            req.add_header("Authorization", f"Bearer {self._tok}")
        if req.full_url.startswith(MEM0_API):
            # SPEC §60: inside _spaces.acting_in(<work scope>) every request
            # carries that space's header; outside it, nothing changes.
            for k, v in _spaces.header().items():
                req.add_header(k, v)
        return req
urllib.request.install_opener(urllib.request.build_opener(_BrainAuth))

LLM_URL  = _secrets.llm_chat_url()
LLM_KEY  = _secrets.llm_key()
DRY_RUN  = os.getenv("DRY_RUN", "") not in ("", "0")

def fetch_users():
    rows = api("/v1/users/?active=true").get("results", [])
    _spaces.load(MEM0_API)
    return rows + _spaces.work_users()          # SPEC §60
HIER_TAGS = {"l2-scenario", "l3-persona"}
SKIP_TAGS = HIER_TAGS | {"digest", "hygiene", "consolidation", "journal-digest", "health-insight", "supersession", "archived-memory", "archived", "superseded"}
MIN_GROUP = 4


def api(path, payload=None, method=None, timeout=60):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(f"{MEM0_API}{path}", method=method or ("POST" if data else "GET"),
        headers={"Content-Type": "application/json"}, data=data)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def llm(prompt, max_tokens=8000):
    req = urllib.request.Request(LLM_URL, method="POST",
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {LLM_KEY}"},
        data=json.dumps({"model": _secrets.llm_model(), "max_tokens": max_tokens, "temperature": 0.2,
                         "chat_template_kwargs": {"enable_thinking": False},
                         "messages": [{"role": "user", "content": prompt}]}).encode())
    with urllib.request.urlopen(req, timeout=240) as r:
        msg = json.load(r)["choices"][0]["message"]
    return (msg.get("content") or msg.get("reasoning_content") or "").strip()


def upsert(user, text, tags, category, existing):
    """existing: {frozenset(tags): memory_id} for this user's hierarchy memories."""
    key = (tags[0], category or "")
    mid = existing.get(key)
    if DRY_RUN:
        print(f"--- DRY {user} {key} ({'update ' + mid[:8] if mid else 'create'}) ---\n"
              f"{_spaces.redact(user, text)}\n")
        return
    if mid:
        api(f"/v1/memories/{mid}", {"memory": text}, method="PATCH")
    else:
        api("/v1/memories/", {"messages": [{"role": "user", "content": text}],
                              "user_id": user, "infer": False,
                              "tags": tags, "category": category,
                              "metadata": {"source_ui": "hierarchy-cron"}})


def main():
    today = date.today().isoformat()
    for u in fetch_users():
        # SPEC §60: a work scope is read and written inside its space only
        with _spaces.acting_in(u["user_id"]):
            one_user(u, today)


def one_user(u, today):
    user, kind = u["user_id"], u.get("kind", "human")
    # limit esplicito: senza, la paginazione predefinita tronca e la persona
    # gia' esistente non entra nella pagina. Il risultato non e' un errore ma
    # un DUPLICATO: `existing` non la trova e upsert() crea invece di aggiornare.
    # Successo davvero: `alice` (778 memorie) si e' ritrovato con tre [Persona]
    # di date diverse, e il consumatore poteva pescare la piu' vecchia.
    res = api(f"/v1/memories/?user_id={user}&limit=3000")
    mems, existing = [], {}
    for m in res.get("results", []):
        meta = m.get("metadata") or {}
        tags = set(meta.get("tags") or [])
        if meta.get("type") in ("coding_session", "journal"):
            continue
        hier = tags & HIER_TAGS
        if hier:
            existing[(next(iter(hier)), meta.get("category") or "")] = m["id"]
            continue
        if tags & SKIP_TAGS:
            continue
        mems.append((meta.get("category") or "altro", m.get("memory", "")))
    if len(mems) < MIN_GROUP:
        print(f"{user}: {len(mems)} memories, skipped")
        return

    groups = {}
    for cat, txt in mems:
        groups.setdefault(cat, []).append(txt)

    who = (u.get("persona_prompt") or "").strip() or u.get("display_name") or user.title()
    l2_texts = []
    for cat, items in sorted(groups.items()):
        if len(items) < MIN_GROUP:
            continue
        listing = "\n".join(f"- {t}" for t in items)[:12000]
        where = (f"the shared work memory of the work space '{_spaces.name_of(user)}' "
                 "(projects, decisions, people's roles — never private lives)"
                 if kind == "work" else f"a personal memory system for {who}")
        text = llm(
            f"You maintain the '{cat}' scenario summary in {where}.\n"
            f"Below are the atomic memories in this category. Write a single cohesive summary "
            f"(8-15 lines, plain prose, no headers) capturing the current overall picture: "
            f"stable facts, ongoing situations, open threads. Prefer recent/current facts when "
            f"items conflict. No invented details, no advice.\n\n{listing}\n\nSummary:")
        if not text:
            continue
        text = f"[Scenario: {cat} — updated {today}] {text}"
        upsert(user, text, ["l2-scenario"], cat, existing)
        l2_texts.append(text)
        print(f"{user}/{cat}: L2 from {len(items)} memories")

    if l2_texts:
        joined = "\n\n".join(l2_texts)[:14000]
        if kind == "work":
            persona_prompt = (
                f"From the scenario summaries below, write the profile of the work space "
                f"'{_spaces.name_of(user)}'.\n"
                f"FORMAT: one fact per line, max 14 lines, telegraphic. No connective prose, "
                f"no evaluative sentences. Keep names, dates, deadlines and numbers.\n"
                f"COVER: projects and their state, who does what, decisions, deadlines, open "
                f"threads. Nothing about anyone's private life. No invented details.\n\n"
                f"{joined}\n\nProfile:")
        elif kind == "agent":
            persona_prompt = (
                f"From the scenario summaries below, write the system profile of {who}.\n"
                f"FORMAT: one fact per line, max 14 lines, telegraphic. No connective prose, "
                f"no evaluative sentences, no restating the question. Keep names, versions, "
                f"ports, dates and numbers; drop adjectives.\n"
                f"COVER: hardware, running services and stack, recent changes, known issues, "
                f"open threads. No invented details.\n\n{joined}\n\nProfile:")
        else:
            persona_prompt = (
                f"From the scenario summaries below, write the profile of {who}.\n"
                f"FORMAT: one fact per line, max 14 lines, telegraphic. No connective prose "
                f"and no evaluative sentences — write 'Mutuo con la banca X, cointestato con "
                f"Anna', NOT 'their financial profile is anchored by a joint mortgage which "
                f"represents a significant commitment'. Keep names, dates, amounts and places; "
                f"drop adjectives.\n"
                f"COVER: identity, household, health, finances, work, interests, current "
                f"projects and open threads. No invented details.\n\n{joined}\n\nProfile:")
        persona = llm(persona_prompt)
        if persona:
            upsert(user, f"[Persona — updated {today}] {persona}",
                   ["l3-persona"], None, existing)
            print(f"{user}: L3 persona updated")


if __name__ == "__main__":
    main()
