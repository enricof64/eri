#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""demo-seed: put a small, fully SYNTHETIC household into a running ERI stack (SPEC 831).

    ./install.sh --demo                 # the installer calls this at the end
    ./install.sh --demo-reset           # removes only what this script created
    docker compose exec -T eri-brain-api python - seed  [--force-demo] < scripts/demo-seed.py
    docker compose exec -T eri-brain-api python - reset               < scripts/demo-seed.py
    docker compose exec -T eri-brain-api python - status              < scripts/demo-seed.py
    docker compose exec -T eri-brain-api python - ask alice "What does the boiler contract say about cancellation?" < scripts/demo-seed.py

Runs INSIDE the eri-brain-api container (like install/smoke.py): the tokens come from
the container's environment and are never printed. Standard library only, so the
same file can also run from a laptop against a demo server (set ERI_BRAIN_API_URL,
RAG_API_URL, BRAIN_ADMIN_TOKEN and BRAIN_REST_TOKEN).

What it creates (every value invented; names and facts are the ones of the offline
benchmark corpus, eri-brain-api/tests/bench/corpus.py, so there is ONE fictional world):
  * three scopes: `demo-alice` and `demo-bob` (people) and `demo-family` (a shared
    scope both belong to). Their ids start with `demo-`, their e-mails end with
    `@eri-demo.example`: that pair is the marker;
  * ten documents in the source `demo` (a contract, a utility bill, appliance
    manuals, notes), each in exactly one scope: Alice's contract is invisible to Bob;
  * a few memories (verbatim, tagged `demo-seed`, no LLM call) and a journal entry each.

What it will NOT do:
  * touch a person it did not create. A `demo-*` id whose data or e-mail does not
    carry the marker stops the run, even with --force-demo;
  * run on an install that already holds data of other people (documents or memories
    of any non-demo account) unless --force-demo is given. --force-demo only lifts
    that one refusal: it still writes and deletes nothing outside the demo accounts;
  * seed contacts, tasks or calendar events: those live in separate backends (Monica,
    a CalDAV server) that the core install does not have.
"""
import argparse
import datetime
import hashlib
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "packages"))
from brain_core import compat_env  # noqa: E402

EMAIL_DOMAIN = "eri-demo.example"
DEMO_SOURCE = "demo"
DEMO_TAG = "demo-seed"
DOC_PREFIX = "demo/"

FAMILY, ALICE, BOB = "demo-family", "demo-alice", "demo-bob"
# (user_id, display name, kind, member of)
USERS = [
    (FAMILY, "Family (demo)", "shared", []),
    (ALICE, "Alice (demo)", "human", [FAMILY]),
    (BOB, "Bob (demo)", "human", [FAMILY]),
]
DEMO_IDS = [u[0] for u in USERS]

# ── the synthetic corpus ────────────────────────────────────────────────────
# (scope, doc id under demo/, title, text). Invented companies, invented figures
# (the figures marked * come from the benchmark corpus); contact data in reserved
# ranges only: +1 555 01xx, example.com, 192.0.2.x.

DOCS = [
    (ALICE, "alice/boiler-maintenance-contract", "Boiler maintenance contract - Aerolux Heating", """\
BOILER MAINTENANCE CONTRACT No. DEMO-BM-2041
Between Aerolux Heating Services (the Provider) and Alice Demo, 12 Example Lane, Lindenmoor (the Customer).

1. Service. The Provider carries out one annual inspection of the gas boiler (model Selva B-20) between
September and November, replaces the wear parts listed in Annex A and answers breakdown calls within 48 hours.
2. Price. The yearly fee is 189 euro including VAT, invoiced each October.
3. Term and cancellation. The contract runs for 24 months from 1 October and renews tacitly for periods of 12
months. Either party may cancel before a renewal by registered letter with 60 days' notice. Cancelling inside
the first 24 months costs an early termination fee equal to the fees for the remaining months, capped at 150 euro.
4. Liability. The Provider is liable for faults of the work it performed for 12 months; the Customer must give
access to the boiler room.
Contact: service@aerolux.example.com, +1 555 0101.""".strip()),
    (ALICE, "alice/electricity-bill-march", "Electricity bill, March - Voltara", """\
VOLTARA ENERGY - ELECTRICITY BILL, MARCH
Customer: Alice Demo. Account ACCT-DEMO-0001. Supply point 12 Example Lane, Lindenmoor.
Period 1 February - 28 February. Meter reading 14,820 kWh (previous 14,300 kWh): 520 kWh used.
Price: 0.21 euro per kWh*, fixed monthly charge 6.50 euro. Energy 109.20 euro, fixed charge 6.50 euro, VAT 10%.
Total due: 127.63 euro by 15 March. Pay online or at any partner counter. Questions: support@voltara.example.com.
Note: your fixed-price offer ends in September; we will write to you two months before.""".strip()),
    (ALICE, "alice/dishwasher-manual", "Dishwasher Kestrel DW-300: quick manual", """\
KESTREL DW-300 DISHWASHER - QUICK MANUAL
Programs: Eco 50 degrees (3 h 10 min), Auto 45-65 degrees (1 h 50 min), Quick 30 min, Intensive 70 degrees.
Salt and rinse aid: refill the salt when the SALT light is on; set water hardness with the dial under the lower rack.
Error codes: E1 water inlet blocked (check the tap and the hose filter); E4 overflow, switch off and call service;
E7 heater fault. Clean the filter every month: turn it a quarter turn and rinse under the tap.
Warranty: 24 months from the date on the receipt. Service line +1 555 0102.""".strip()),
    (ALICE, "alice/kitchen-renovation-notes", "Notes: kitchen renovation plan", """\
Kitchen renovation, rough plan. Budget 6,500 euro. Quotes from Casa Verde (cabinets, 3,100 euro) and Brightmill
Interiors (worktop, 1,250 euro). Electrician on Thursday 14 May. Decide the tiles by the end of April: white
matt or light green. Ask the landlord about moving the gas pipe. Keep the receipts in the shared folder.""".strip()),
    (BOB, "bob/car-insurance-policy", "Car insurance policy summary - Marlin 90", """\
CAR INSURANCE - POLICY SUMMARY
Policyholder: Bob Demo. Policy POL-DEMO-0007. Vehicle: Marlin 90, plate DEMO 123.
Cover: third-party liability, theft and fire, glass. No collision cover. Deductible 250 euro for theft.
Premium: 412 euro per year*, paid in two instalments (1 January and 1 July). Bonus class 3.
The policy renews on 1 January; to cancel, write to the insurer at least 30 days before the renewal date.
Claims line +1 555 0103 (24 h). Roadside assistance included within 50 km.""".strip()),
    (BOB, "bob/internet-contract", "Internet contract - Wavecrest Fibre", """\
WAVECREST FIBRE - INTERNET CONTRACT No. DEMO-WF-0332
Customer: Bob Demo. Plan: Fibre 500 (500 Mbit/s down, 100 up). 29.90 euro per month for the first 12 months,
then 39.90 euro. Minimum term 24 months. Notice period 60 days*, by e-mail to cancel@wavecrest.example.com.
Modem rental 3 euro per month. Static address on request. Support +1 555 0104.""".strip()),
    (BOB, "bob/washing-machine-manual", "Washing machine Orbit WM-2: programs and warranty", """\
ORBIT WM-2 WASHING MACHINE
Programs: Cotton 40/60 degrees, Synthetics 40, Delicates 30, Wool 20, Quick 15 min, Drum clean 90 degrees.
Load: max 8 kg cotton, 4 kg wool. Detergent drawer: I pre-wash, II main wash, flower symbol softener.
Error codes: F02 water inlet, F05 drain pump blocked (clean the pump filter behind the bottom flap), F13 door lock.
Warranty: 24 months, valid until June 2028* for this unit (receipt on file). Service +1 555 0105.""".strip()),
    (BOB, "bob/hiking-trip-notes", "Notes: autumn hiking trip", """\
Hiking trip, first weekend of October, the coastal path from Roccaverde to Marenzo: about 18 km, 6 h walking,
two huts on the way (book the first by 1 September). Pack rain jacket, 2 litres of water, first-aid kit.
Bob is allergic to peanuts: tell the hut kitchen when booking. Meeting point: the station car park at 7:30.""".strip()),
    (FAMILY, "family/house-rules-and-contacts", "Family: house rules and useful numbers", """\
The family dinner on Sundays is at 13:00*. The recycling bins go out on Wednesday evening*. The family shares a
streaming subscription called Cinevela*. Boiler service is due every October (see Alice's contract); the
plumber's number is +1 555 0106. The holiday cottage near Lake Verdana is booked through
bookings@verdana-cottage.example.com. Spare house key: with the neighbour at number 14.""".strip()),
    (FAMILY, "family/appliance-warranties", "Family: appliance warranties and receipts", """\
Appliance list. Dishwasher Kestrel DW-300: warranty 24 months from purchase, receipt in the blue folder.
Washing machine Orbit WM-2: warranty until June 2028. Fridge Borea F-12: 5 years on the compressor.
For any claim keep the receipt and the serial number; photograph the error code before calling service.""".strip()),
]

# (scope, text, category, extra tags)
MEMORIES = [
    (ALICE, "Alice lives in Lindenmoor and works at Nordwick Labs.", "personal", ["home", "work"]),
    (ALICE, "Alice's electricity contract is with Voltara at 0.21 euro per kWh.", "finance", ["utilities"]),
    (ALICE, "Alice's monthly rent is 780 euro.", "finance", ["housing"]),
    (BOB, "Bob lives in Marenzo and works at Quarzo Systems.", "personal", ["home", "work"]),
    (BOB, "Bob is allergic to peanuts.", "health", ["allergy"]),
    (BOB, "Bob's gas contract with Aerolux has a fixed price of 0.92 euro per cubic metre.", "finance", ["utilities"]),
    (FAMILY, "The family dinner on Sundays is at 13:00.", "personal", ["routine"]),
    (FAMILY, "The recycling bins go out on Wednesday evening.", "personal", ["routine"]),
]

# (scope, days ago, text)
JOURNAL = [
    (ALICE, 3, "Called the boiler service to confirm the October inspection; they will write back with a date."),
    (BOB, 5, "Walked the first stretch of the coastal path, 9 km, knee fine. Booked the first hut."),
]

QUESTIONS = [
    ("alice", "What does the boiler contract say about cancellation?", "visible to Alice only"),
    ("bob", "What does the boiler contract say about cancellation?", "Bob gets no answer from Alice's documents"),
    ("bob", "Until when is the washing machine under warranty?", "June 2028, with a citation"),
    ("both", "When is the family dinner on Sundays?", "the shared family scope, visible to both"),
]


# ── plumbing ────────────────────────────────────────────────────────────────

class Stop(Exception):
    """A refusal or a failure to report in one line (exit code in .code)."""
    def __init__(self, msg, code=1):
        super().__init__(msg)
        self.code = code


def _secrets():
    return [v for k, v in os.environ.items()
            if v and len(v) >= 8 and any(w in k for w in ("KEY", "TOKEN", "SECRET", "PASSWORD"))]


def clean(text):
    text = str(text)
    for s in _secrets():
        text = text.replace(s, "***")
    return " ".join(text.split())[:300]


class Api:
    """The two HTTP services, behind one method so tests replace it."""

    def __init__(self, mem0=None, rag=None, admin=None, rest=None):
        self.mem0 = (mem0 or compat_env.get("ERI_BRAIN_API_URL", "MEM0_API_URL",  # compat:old-name
                                            "MEM0_API") or "http://127.0.0.1:8050").rstrip("/")  # compat:old-name
        self.rag = (rag or os.environ.get("RAG_API_URL") or "http://eri-rag-api:8771").rstrip("/")
        self.admin = admin if admin is not None else os.environ.get("BRAIN_ADMIN_TOKEN", "")
        self.rest = rest if rest is not None else os.environ.get("BRAIN_REST_TOKEN", "")

    def call(self, method, base, path, body=None, timeout=120):
        """(status, parsed json or text). `base` is 'mem0' or 'rag'."""
        url = (self.mem0 if base == "mem0" else self.rag) + path
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method)
        if data is not None:
            req.add_header("Content-Type", "application/json")
        # REST_AUTH_MODE=enforce wants the bearer; admin routes also want the admin header.
        req.add_header("Authorization", "Bearer " + self.rest)
        req.add_header("X-Admin-Token", self.admin)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw, status = r.read(), r.status
        except urllib.error.HTTPError as e:
            raw, status = e.read(), e.code
        except (urllib.error.URLError, OSError) as e:
            raise Stop(f"cannot reach {base} ({clean(e)}): is the stack up? (docker compose ps)") from None
        try:
            return status, json.loads(raw or b"null")
        except ValueError:
            return status, raw.decode("utf-8", "replace")


def q(s):
    return urllib.parse.quote(str(s), safe="")


def need(status, body, what, ok=(200, 201)):
    if status not in ok:
        raise Stop(f"{what} failed: HTTP {status} {clean(body)}")
    return body


def demo_email(uid):
    return f"{uid}@{EMAIL_DOMAIN}"


def is_marked_user(rec):
    emails = [str(e).lower() for e in (rec.get("emails") or [])]
    return bool(emails) and all(e.endswith("@" + EMAIL_DOMAIN) for e in emails)


# ── reading the installation ────────────────────────────────────────────────

def list_users(api):
    st, body = api.call("GET", "mem0", "/v1/users/")
    body = need(st, body, "listing the users")
    rows = body.get("results") if isinstance(body, dict) else body
    return [r for r in (rows or []) if isinstance(r, dict) and r.get("user_id")]


def memories_of(api, uid):
    st, body = api.call("GET", "mem0", f"/v1/memories/?user_id={q(uid)}&limit=1000")
    body = need(st, body, "listing memories")
    return [m for m in (body.get("results") or []) if isinstance(m, dict)]


def sources_of(api, uid, source=None):
    path = f"/v1/sources?user_id={q(uid)}" + (f"&source={q(source)}" if source else "")
    st, body = api.call("GET", "rag", path)
    body = need(st, body, "listing documents")
    return [s for s in (body.get("sources") or []) if isinstance(s, dict)]


def _tags(m):
    return {str(t) for t in ((m.get("metadata") or {}).get("tags") or [])}


def real_data_of_others(api, users):
    """How many other accounts hold documents or memories. Counts only: ids can be names."""
    n = 0
    for u in users:
        uid = u["user_id"]
        if uid in DEMO_IDS:
            continue
        mems = [m for m in memories_of(api, uid) if "install-check" not in _tags(m)]
        if mems or sources_of(api, uid):
            n += 1
    return n


def check_demo_accounts(api, users):
    """A `demo-*` id that is not ours (no e-mail marker, or rows without our marker) stops
    everything, with or without --force-demo."""
    by_id = {u["user_id"]: u for u in users}
    for uid in DEMO_IDS:
        rec = by_id.get(uid)
        if rec is None:
            continue
        if not is_marked_user(rec):
            raise Stop(f"the account '{uid}' exists but was not created by the demo seeder (no demo e-mail "
                       "marker). Nothing was changed.", 3)
        for m in memories_of(api, uid):
            if DEMO_TAG not in _tags(m):
                raise Stop(f"the account '{uid}' has a memory that is not demo data. Nothing was changed.", 3)
        for s in sources_of(api, uid):
            if s.get("source") != DEMO_SOURCE or not str(s.get("doc_id", "")).startswith(DOC_PREFIX):
                raise Stop(f"the account '{uid}' has a document that is not demo data. Nothing was changed.", 3)


# ── seed ────────────────────────────────────────────────────────────────────

def ensure_users(api, users, say):
    by_id = {u["user_id"]: u for u in users}
    for uid, name, kind, member_of in USERS:        # the shared scope comes first in USERS
        rec = by_id.get(uid)
        if rec is None:
            body = {"user_id": uid, "display_name": name, "kind": kind,
                    "emails": [demo_email(uid)], "memberships": member_of}
            need(*api.call("POST", "mem0", "/v1/users/", body), f"creating {uid}")
            say(f"account {uid} created")
        else:
            patch = {"memberships": member_of, "display_name": name}
            if rec.get("active") is False:
                patch["active"] = True
            need(*api.call("PATCH", "mem0", f"/v1/users/{q(uid)}", patch), f"updating {uid}")
            say(f"account {uid} already there")


def ingest_docs(api, say):
    total = 0
    for uid, doc_id, title, text in DOCS:
        full = DOC_PREFIX + doc_id
        body = {"text": text, "source": DEMO_SOURCE, "title": title, "doc_id": full, "file_type": "text",
                "user_id": uid, "content_hash": hashlib.sha256(text.encode()).hexdigest(),
                "tags": [DEMO_TAG], "category": "demo"}
        res = need(*api.call("POST", "rag", "/v1/ingest", body, timeout=300), f"indexing '{title}'")
        total += 1
        say(f"document {full}: {res.get('status') or 'stored'} ({uid})", quiet=True)
    say(f"{total} documents indexed in source '{DEMO_SOURCE}'")


def add_memories(api, say):
    added = 0
    for uid in (ALICE, BOB, FAMILY):
        have = [(m.get("memory") or "") for m in memories_of(api, uid)]
        for scope, text, category, tags in MEMORIES:
            if scope != uid or any(text in h for h in have):
                continue
            body = {"messages": [{"role": "user", "content": text}], "user_id": uid, "infer": False,
                    "category": category, "tags": [DEMO_TAG] + tags}
            need(*api.call("POST", "mem0", "/v1/memories/", body), "writing a memory")
            added += 1
        for scope, days, text in JOURNAL:
            if scope != uid or any(text in h for h in have):
                continue
            day = (datetime.date.today() - datetime.timedelta(days=days)).isoformat()
            body = {"text": text, "date": day, "user_id": uid, "tags": [DEMO_TAG], "source_ui": "demo-seed"}
            need(*api.call("POST", "mem0", "/v1/journal/", body), "writing a journal entry")
            added += 1
    say(f"{added} new memories and journal entries")


def verify(api, say):
    """Prove isolation with the RAG's own search: Alice's contract is found in Alice's scope and not in Bob's."""
    probe = "boiler maintenance contract cancellation notice"

    def titles(scopes):
        st, body = api.call("POST", "rag", "/v1/search", {"query": probe, "user_ids": scopes, "limit": 5}, timeout=120)
        if st != 200:
            return None
        rows = body.get("results") if isinstance(body, dict) else body
        return {str(r.get("title") or (r.get("payload") or {}).get("title") or "") for r in (rows or [])}
    a, b = titles([ALICE, FAMILY]), titles([BOB, FAMILY])
    if a is None or b is None:
        say("check skipped: the search did not answer (is the embedding model reachable?)", warn=True)
        return False
    own = any("Boiler maintenance contract" in t for t in a)
    leak = any("Boiler maintenance contract" in t for t in b)
    if own and not leak:
        say("check ok: Alice finds her boiler contract, Bob's scope does not return it")
        return True
    say(f"check FAILED: alice_finds={own} bob_finds={leak}", warn=True)
    return False


def _say(msg, quiet=False, warn=False):
    if quiet:
        return
    print(("    !! " if warn else "    ") + msg if msg else "")


def seed(api, force=False, dry_run=False, say=None):
    say = say or _say
    users = list_users(api)
    check_demo_accounts(api, users)
    others = real_data_of_others(api, users)
    if others and not force:
        raise Stop(f"this install already holds data in {others} other account(s). The demo is for an empty "
                   "install or a separate demo instance. To add the demo anyway (it only ever touches the "
                   "demo accounts), run again with --force-demo.", 2)
    if dry_run:
        say(f"dry run: would create {len(USERS)} accounts, index {len(DOCS)} documents, "
            f"write {len(MEMORIES)} memories and {len(JOURNAL)} journal entries")
        return 0
    ensure_users(api, users, say)
    ingest_docs(api, say)
    add_memories(api, say)
    ok = verify(api, say)
    say("")
    say("Try it, in the terminal (the search of each person's own scope, with its sources):")
    for who, question, why in QUESTIONS:
        for w in ("alice", "bob") if who == "both" else (who,):
            say(f"  ./install.sh --demo-ask {w} \"{question}\"   # {why}")
    return 0 if ok else 1


# ── reset ───────────────────────────────────────────────────────────────────

def reset(api, dry_run=False, say=None):
    say = say or _say
    users = list_users(api)
    check_demo_accounts(api, users)
    present = [u for u in users if u["user_id"] in DEMO_IDS]
    if not present:
        say("nothing to remove: no demo accounts")
        return 0
    docs = mems = 0
    for u in present:
        uid = u["user_id"]
        for s in sources_of(api, uid, DEMO_SOURCE):
            docs += 1
            if not dry_run:
                path = f"/v1/source/{urllib.parse.quote(str(s['doc_id']), safe='/')}?source={q(DEMO_SOURCE)}&user_id={q(uid)}"
                need(*api.call("DELETE", "rag", path), "deleting a document")
        for m in memories_of(api, uid):
            mems += 1
            if not dry_run:
                need(*api.call("DELETE", "mem0", f"/v1/memories/{q(m['id'])}?skip_trail=true"), "deleting a memory")
        if not dry_run and u.get("active") is not False:
            # soft: the registry has no hard delete (docs: a person's rows are removed by hand);
            # a later --demo re-activates the account
            need(*api.call("DELETE", "mem0", f"/v1/users/{q(uid)}"), f"deactivating {uid}")
    say(f"{'would remove' if dry_run else 'removed'} {docs} documents and {mems} memories; "
        f"{len(present)} demo accounts {'would be ' if dry_run else ''}deactivated")
    return 0


def ask(api, who, question, say=None):
    """Search AS one demo person (their scope plus the shared family scope) and print what comes back with its
    source: the isolation and the citations, in the terminal, with no sign-in and no model call."""
    say = say or _say
    if who not in ("alice", "bob"):
        raise Stop("ask needs alice or bob: ask alice \"your question\"", 2)
    if not question.strip():
        raise Stop("ask needs a question", 2)
    st, body = api.call("POST", "rag", "/v1/search", {"query": question, "user_ids": [f"demo-{who}", FAMILY], "limit": 3})
    rows = (need(st, body, "searching") or {}).get("results") or []
    if not rows:
        say(f"{who}: nothing found in the scopes of {who} and the family.")
        return 0
    for i, r in enumerate(rows, 1):
        text = " ".join(str(r.get("text") or "").split())
        say(f"[{i}] {r.get('title') or 'untitled'}: {text[:200]}")
    return 0


def status(api, say=None):
    say = say or _say
    users = list_users(api)
    present = [u["user_id"] for u in users if u["user_id"] in DEMO_IDS]
    say(f"demo accounts present: {len(present)} of {len(DEMO_IDS)}")
    for uid in present:
        say(f"  {uid}: {len(sources_of(api, uid, DEMO_SOURCE))} documents, "
            f"{len([m for m in memories_of(api, uid) if DEMO_TAG in _tags(m)])} memories")
    return 0


def main(argv=None, api=None):
    ap = argparse.ArgumentParser(prog="demo-seed", description=__doc__.split("\n")[0])
    ap.add_argument("command", choices=["seed", "reset", "status", "ask"])
    ap.add_argument("words", nargs="*", help="ask: alice|bob, then the question")
    ap.add_argument("--force-demo", action="store_true",
                    help="seed even when other accounts already hold data (still touches only the demo accounts)")
    ap.add_argument("--dry-run", action="store_true", help="say what would happen, change nothing")
    args = ap.parse_args(argv)

    say = _say
    try:
        api = api or Api()
        if args.command == "status":
            return status(api, say)
        if args.command == "reset":
            return reset(api, args.dry_run, say)
        if args.command == "ask":
            return ask(api, (args.words or [""])[0], " ".join(args.words[1:]), say)
        return seed(api, args.force_demo, args.dry_run, say)
    except Stop as e:
        print("    STOP: " + clean(e))
        return e.code
    except Exception as e:  # noqa: BLE001 - one readable line, never a traceback with the environment
        print(f"    STOP: {type(e).__name__}: {clean(e)}")
        return 1


if __name__ == "__main__":
    # `python - seed < demo-seed.py` puts `-` in argv[0]; the arguments after it are ours.
    sys.exit(main(sys.argv[1:]))
