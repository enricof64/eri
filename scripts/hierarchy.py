#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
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
                   a single hit, and can feed an AGENTS.md sync.

Upserts in place (eri-brain-api POST /v1/memories/hierarchy replaces the existing summary, found in SQL) so there is always
exactly one L2 per (user, category) and one L3 per user, each carrying `provenance.derived_from` (counts by kind, how many a
person confirmed, the weakest kind, source ids). Unconfirmed document facts of a sensitive category (preference, health,
identity, relationship) never enter a summary. DRY_RUN=1 prints the plan and the text, writes nothing.
`--plan` prints counts only (no model call, no write): what a regeneration would create, update and retire.
HIERARCHY_CLEANUP=1 additionally retires (soft, `superseded`) older duplicate copies; off by default.
"""
import json, os, urllib.request
from datetime import date
import _secrets
import _spaces

ERI_BRAIN_API_URL = "http://localhost:8050"

# Second Brain REST auth: transparently add the bearer token (from
# cron-tokens.env) to every request aimed at eri-brain-api.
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
LLM_KEY  = _secrets.llm_key()
DRY_RUN  = os.getenv("DRY_RUN", "") not in ("", "0")

def fetch_users():
    rows = api("/v1/users/?active=true").get("results", [])
    _spaces.load(ERI_BRAIN_API_URL)
    return rows + _spaces.work_users()          # SPEC §60
HIER_TAGS = {"l2-scenario", "l3-persona"}
SKIP_TAGS = HIER_TAGS | {"digest", "hygiene", "consolidation", "journal-digest", "health-insight", "supersession", "archived-memory", "archived", "superseded"}
MIN_GROUP = 4


def api(path, payload=None, method=None, timeout=60):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(f"{ERI_BRAIN_API_URL}{path}", method=method or ("POST" if data else "GET"),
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


_WEAKEST_ORDER = ("unknown", "conversation", "imported", "derived", "document", "stated")


def provenance_of(items):
    """What a summary was built from, for its `provenance.derived_from`: counts by kind, how many were confirmed by a person,
    the weakest kind present (a document nobody confirmed is weaker than a stated fact), and up to 50 source ids."""
    by_kind, confirmed = {}, 0
    for it in items:
        by_kind[it["kind"]] = by_kind.get(it["kind"], 0) + 1
        confirmed += 1 if it.get("confirmed") else 0
    weakest = next((k for k in _WEAKEST_ORDER if k in by_kind), "unknown") if by_kind else "unknown"
    return {"total": len(items), "by_kind": by_kind, "confirmed": confirmed, "weakest": weakest,
            "source_ids": [it["id"] for it in items[:50]]}


def upsert(user, level, text, category, derived):
    """Replace the summary of (user, level, category) in place, with its provenance: the server finds the existing one in SQL, so
    there is never a second copy. HIERARCHY_CLEANUP=1 also retires older copies left by the former limit=3000 bug (soft)."""
    body = {"user_id": user, "level": level, "category": category, "text": text, "derived_from": derived,
            "cleanup": os.getenv("HIERARCHY_CLEANUP", "") not in ("", "0"), "dry_run": DRY_RUN}
    res = api("/v1/memories/hierarchy", body)
    if DRY_RUN:
        print(f"--- DRY {user} {level}/{category or '-'} ({res['action']}, {res['copies']} copies, retire {res['retire']}) ---\n"
              f"{_spaces.redact(user, text)}\n")
    return res


def main():
    today = date.today().isoformat()
    for u in fetch_users():
        # SPEC §60: a work scope is read and written inside its space only
        with _spaces.acting_in(u["user_id"]):
            one_user(u, today)


def plan(u):
    """--plan: what a regeneration from scratch WOULD do, counts only, no model call and no write."""
    user = u["user_id"]
    inp = api(f"/v1/memories/summary-input?user_id={user}")
    ex = api(f"/v1/memories/hierarchy?user_id={user}").get("results", [])
    groups = {}
    for it in inp.get("results", []):
        groups.setdefault(it["category"], []).append(it)
    copies = {}
    for e in ex:
        copies.setdefault((e["level"], e["category"]), []).append(e["id"])
    print(f"{user}: {len(inp.get('results', []))} memories usable, left out {inp.get('left_out')}")
    for cat, items in sorted(groups.items()):
        if len(items) < MIN_GROUP:
            continue
        n = len(copies.get(("l2-scenario", cat), []))
        pv = provenance_of(items)
        print(f"  L2 {cat}: {len(items)} memories ({pv['by_kind']}, {pv['confirmed']} confirmed) -> "
              f"{'update' if n else 'create'}; existing copies {n}, would retire {max(0, n - 1)}")
    print(f"  L3 persona: existing copies {len(copies.get(('l3-persona', ''), []))}")
    orphans = [k for k in copies if k[0] == "l2-scenario" and len(groups.get(k[1], [])) < MIN_GROUP]
    if orphans:
        print(f"  L2 summaries whose category has fewer than {MIN_GROUP} usable memories: {len(orphans)} categories (kept, not rewritten)")


def one_user(u, today):
    user, kind = u["user_id"], u.get("kind", "human")
    # The input and the existing summaries come from two SQL-backed reads (eri-brain-api lifecycle.py), no page limit: the former
    # `GET /v1/memories/?limit=3000` truncated BEFORE the superseded filter, missed the existing summaries and created a
    # new one every week (162 live copies for a person with ~6,800 rows). Unconfirmed document facts of a sensitive category
    # are left out by the server.
    res = api(f"/v1/memories/summary-input?user_id={user}")
    mems = res.get("results", [])
    if len(mems) < MIN_GROUP:
        print(f"{user}: {len(mems)} memories, skipped")
        return
    left_out = res.get("left_out") or {}

    groups = {}
    for m in mems:
        groups.setdefault(m["category"], []).append(m)

    who = (u.get("persona_prompt") or "").strip() or u.get("display_name") or user.title()
    l2_texts, l2_items = [], []
    for cat, group in sorted(groups.items()):
        if len(group) < MIN_GROUP:
            continue
        items = [m["memory"] for m in group]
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
        upsert(user, "l2", text, cat, {**provenance_of(group), "left_out": left_out})
        l2_texts.append(text)
        l2_items.extend(group)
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
                f"open threads. No invented details. Write in the language of the summaries; do not translate.\n\n{joined}\n\nProfile:")
        else:
            persona_prompt = (
                f"From the scenario summaries below, write the profile of {who}.\n"
                f"FORMAT: one fact per line, max 14 lines, telegraphic. No connective prose "
                f"and no evaluative sentences — write 'Mortgage with bank X, co-signed with "
                f"Anna', NOT 'their financial profile is anchored by a joint mortgage which "
                f"represents a significant commitment'. Keep names, dates, amounts and places; "
                f"drop adjectives.\n"
                f"COVER: identity, household, health, finances, work, interests, current "
                f"projects and open threads. No invented details. Write in the language of the summaries; do not translate.\n\n{joined}\n\nProfile:")
        persona = llm(persona_prompt)
        if persona:
            upsert(user, "l3", f"[Persona — updated {today}] {persona}", None, {**provenance_of(l2_items), "left_out": left_out})
            print(f"{user}: L3 persona updated")


if __name__ == "__main__":
    import sys
    if "--plan" in sys.argv:
        for _u in fetch_users():
            with _spaces.acting_in(_u["user_id"]):
                plan(_u)
    else:
        main()
