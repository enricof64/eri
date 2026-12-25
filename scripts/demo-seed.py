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
  * a few memories (verbatim, tagged `demo-seed`, no LLM call) and a journal entry each;
  * with `--modules all` (the demo server; the default is `brain`) the other modules, from scripts/demo_world.py (a pure generator: the same household for the same --anchor day):
    tasks, contacts (+ notes, interactions, yearly birthday reminders), a calendar (recurring dinner and bins, birthdays,
    one-off events), notes, chat history, and ~320 invented mail messages imported through the mail import route.
    Each runs through the public routes as the person; a module whose backend the install lacks is skipped, with the
    reason, and never stops the run. `--modules brain,tasks` picks some; `--export-dir DIR` also writes the files
    tree, the finance statements (loaded by demo-seed-files.py / demo-seed-finance.py in their own containers) and
    the phone data (calls, threads: no server-side store exists for them).

What it will NOT do:
  * touch a person it did not create. A `demo-*` id whose data or e-mail does not
    carry the marker stops the run, even with --force-demo;
  * run on an install that already holds data of other people (documents or memories
    of any non-demo account) unless --force-demo is given. --force-demo only lifts
    that one refusal: it still writes and deletes nothing outside the demo accounts;
  * write where a module has no route (contacts and mail archives cannot be deleted by API: the nightly job of
    docs/operate/demo-server.md wipes their volumes).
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
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:                                    # the image that runs this carries one of them (brain_core, or the shared copy)
    from brain_core import compat_env  # noqa: E402
except ImportError:
    try:
        import compat_env  # noqa: E402
    except ImportError:
        class compat_env:                # minimal stand-in: the first name that is set and not empty
            @staticmethod
            def get(*names, default=None):
                return next((os.environ[n] for n in names if os.environ.get(n)), default)

try:                                    # next to this file; piped into a container, install/demo.sh puts it in front instead
    from demo_world import build_world  # noqa: E402,F401
except ImportError:
    pass

EMAIL_DOMAIN = "eri-demo.example"
DEMO_SOURCE = "demo"
DEMO_TAG = "demo-seed"
DOC_PREFIX = "demo/"

FAMILY, ALICE, BOB = "demo-family", "demo-alice", "demo-bob"
REVIEWER = "demo-reviewer"      # made by scripts/demo-reviewer.py, never by this file; seeded here only when it exists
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

    def __init__(self, mem0=None, rag=None, admin=None, rest=None, assist=None):
        self.assist = (assist or os.environ.get("ASSIST_URL") or "http://brain-assist:8000").rstrip("/")
        self.mem0 = (mem0 or compat_env.get("ERI_BRAIN_API_URL", "MEM0_API_URL",  # compat:old-name
                                            "MEM0_API") or "http://127.0.0.1:8050").rstrip("/")  # compat:old-name
        self.rag = (rag or os.environ.get("RAG_API_URL") or "http://eri-rag-api:8771").rstrip("/")
        self.admin = admin if admin is not None else os.environ.get("BRAIN_ADMIN_TOKEN", "")
        self.rest = rest if rest is not None else os.environ.get("BRAIN_REST_TOKEN", "")

    def call(self, method, base, path, body=None, timeout=120, token=None, raw=None, service=False):
        """(status, parsed json or text). `base` is 'mem0', 'rag' or 'assist' (brain-assist: the routes of the apps, which
        need the person's own `token`). `raw` sends bytes as they are (a mail chunk). `service=True` sends the service
        bearer ALONE: with an admin header beside it the admin wins, and the service-only routes (/v1/app-login/*) refuse it."""
        url = {"mem0": self.mem0, "rag": self.rag, "assist": self.assist}[base] + path
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        req = urllib.request.Request(url, data=data, method=method)
        if data is not None:
            req.add_header("Content-Type", "application/octet-stream" if raw is not None else "application/json")
        # REST_AUTH_MODE=enforce wants the bearer; admin routes also want the admin header.
        req.add_header("Authorization", "Bearer " + (token or self.rest))
        if token is None and not service:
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
    if st == 500:
        # Seen on the first boot of a demo stack: the memory tables are created by the first write, so a store nobody has
        # written to answers 500 to a list. Nothing to list; a write that really fails fails loudly below.
        return []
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
        if uid in DEMO_IDS or (uid == REVIEWER and is_marked_user(u)):      # ours: the review account is made by demo-reviewer.py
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


def ingest_docs(api, say, reviewer=False):
    total = 0
    docs = list(DOCS) + ([(REVIEWER, d.replace("alice/", "reviewer/", 1), t, x) for u, d, t, x in DOCS if u == ALICE] if reviewer else [])
    for uid, doc_id, title, text in docs:
        full = DOC_PREFIX + doc_id
        body = {"text": text, "source": DEMO_SOURCE, "title": title, "doc_id": full, "file_type": "text",
                "user_id": uid, "content_hash": hashlib.sha256(text.encode()).hexdigest(),
                "tags": [DEMO_TAG], "category": "demo"}
        res = need(*api.call("POST", "rag", "/v1/ingest", body, timeout=300), f"indexing '{title}'")
        total += 1
        say(f"document {full}: {res.get('status') or 'stored'} ({uid})", quiet=True)
    say(f"{total} documents indexed in source '{DEMO_SOURCE}'")


def add_memories(api, say, anchor=None, reviewer=False):
    added = 0
    mems, journal = list(MEMORIES), list(JOURNAL)
    if "build_world" in globals():       # the larger household: more memories and journal lines, same marker
        extra_m, extra_j = build_world(anchor or datetime.date.today())["brain"].values()
        mems += extra_m
        journal += extra_j
    if reviewer:                         # the review account is Alice's twin
        mems += [(REVIEWER,) + m[1:] for m in mems if m[0] == ALICE]
        journal += [(REVIEWER,) + j[1:] for j in journal if j[0] == ALICE]
    for uid in (ALICE, BOB, FAMILY) + ((REVIEWER,) if reviewer else ()):
        have = [(m.get("memory") or "") for m in memories_of(api, uid)]
        for scope, text, category, tags in mems:
            if scope != uid or any(text in h for h in have):
                continue
            body = {"messages": [{"role": "user", "content": text}], "user_id": uid, "infer": False,
                    "category": category, "tags": [DEMO_TAG] + tags}
            need(*api.call("POST", "mem0", "/v1/memories/", body), "writing a memory")
            added += 1
        for scope, days, text in journal:
            if scope != uid or any(text in h for h in have):
                continue
            day = ((anchor or datetime.date.today()) - datetime.timedelta(days=days)).isoformat()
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


# ── the other modules: tasks, contacts, calendar, notes, chats, mail ─────────
# Each module is optional: a backend the install does not have (a 404/501/503 on the first call) is reported as
# "skipped: <why>" and never stops the run. Everything goes through the public routes of the apps, as the person.

MODULES = ["brain", "tasks", "contacts", "calendar", "notes", "chats", "mail"]
GONE = (404, 501, 503)


class Skip(Exception):
    """A module whose backend this install does not run: said once, never fatal."""


def _world(anchor=None, reviewer=False):
    if "build_world" not in globals():
        raise Skip("scripts/demo_world.py is not next to this file")
    return build_world(anchor or datetime.date.today(), with_reviewer=reviewer)


def reviewer_present(users):
    """The review account exists, is ours (the demo e-mail marker) and is active: only then does it get its twin of the data."""
    rec = {u["user_id"]: u for u in users}.get(REVIEWER)
    return bool(rec and rec.get("active") is not False and is_marked_user(rec))


def _ok(st, body, what, ok=(200, 201, 202, 204)):
    """A write that may say 'not here' (Skip), 'already there' (False) or fail loudly (Stop)."""
    if st in ok:
        return True
    if st in GONE:
        raise Skip(f"{what}: this install has no such backend (HTTP {st})")
    if st in (409, 412):
        return False
    raise Stop(f"{what} failed: HTTP {st} {clean(body)}")


class Person:
    """A short-lived device token of one demo person (`/v1/app-login/mint`), for the routes that act as the caller.
    Minted for one day, revoked at the end of the run. The token never leaves this process."""

    def __init__(self, api, uid):
        self.api, self.uid, self.token = api, uid, ""

    def __enter__(self):
        for i in range(1, 6):
            name = f"app-{self.uid}-seed" + ("" if i == 1 else f"-{i}")
            st, body = self.api.call("POST", "mem0", "/v1/app-login/mint",
                                     {"user_id": self.uid, "name": name, "provider": "demo-seed", "expires_days": 1}, service=True)
            if st == 409:
                continue
            if st in GONE or st == 403:
                raise Skip(f"no device token for {self.uid} (HTTP {st})")
            self.token = need(st, body, "minting a seeding token").get("token", "")
            return self
        raise Skip("too many leftover seeding tokens")

    def __exit__(self, *a):
        if self.token:
            h = hashlib.sha256(self.token.encode()).hexdigest()
            self.api.call("POST", "mem0", "/v1/app-login/revoke", {"token_hash": h}, service=True)
        return False

    def call(self, method, path, body=None, **kw):
        return self.api.call(method, "assist", path, body, token=self.token, **kw)


def seed_tasks(api, world, say):
    have, made = {}, 0
    for t in world["tasks"]:
        uid = t["owner"]
        if uid not in have:
            st, body = api.call("GET", "mem0", f"/v1/tasks/?user_id={q(uid)}&done=all")
            if st in GONE or st == 403 or (st == 200 and isinstance(body, dict) and body.get("configured") is False):
                have[uid] = None
            else:
                have[uid] = {x.get("title") for x in (need(st, body, "listing tasks").get("tasks") or [])}
        if have[uid] is None or t["title"] in have[uid]:
            continue
        body = {"title": t["title"], "due": t["due"], "priority": t["priority"], "labels": t["labels"],
                "notes": t["notes"], "user_id": uid}
        if _ok(*api.call("POST", "mem0", "/v1/tasks/", body), "creating a task"):
            made += 1
    if not any(v is not None for v in have.values()):
        raise Skip("no task store is configured for the demo accounts")
    return f"{made} new tasks"


def seed_contacts(api, world, say):
    c = world["contacts"]
    ids, created, listed = {}, set(), {}
    for p in c["people"]:
        uid = p["owner"]
        if uid not in listed:
            st, body = api.call("GET", "mem0", f"/v1/crm/contacts?user_id={q(uid)}")
            if st in GONE or st == 403:
                raise Skip("no contacts backend (needs the personal-CRM connector or the native contacts service)")
            listed[uid] = {(x.get("first_name"), x.get("last_name")): x.get("id")
                           for x in (need(st, body, "listing contacts").get("contacts") or [])}
        key = (p["first_name"], p["last_name"])
        if key in listed[uid]:
            ids[p["key"]] = listed[uid][key]
            continue
        body = {"first_name": p["first_name"], "last_name": p["last_name"], "nickname": p["nickname"],
                "birthdate": p["birthdate"], "description": p["description"], "email": p["email"],
                "phone": p["phone"], "user_id": uid}
        st, res = api.call("POST", "mem0", "/v1/crm/contacts", body)
        if _ok(st, res, "creating a contact"):
            ids[p["key"]] = (res or {}).get("id")
            created.add(p["key"])
    extra = 0
    # notes, interactions and reminders only for the contacts created in THIS run: a second run adds nothing twice
    for n in c["notes"]:
        if n["contact"] in created and ids.get(n["contact"]):
            body = {"contact_id": ids[n["contact"]], "body": n["body"], "user_id": n["owner"]}
            extra += bool(_ok(*api.call("POST", "mem0", "/v1/crm/notes", body), "a contact note"))
    for a in c["activities"]:
        if a["contact"] in created and ids.get(a["contact"]):
            body = {"contact_id": ids[a["contact"]], "summary": a["summary"], "description": a["description"],
                    "happened_at": a["happened_at"], "user_id": a["owner"]}
            extra += bool(_ok(*api.call("POST", "mem0", "/v1/crm/activities", body), "an interaction"))
    for r in c["reminders"]:
        if r["contact"] in created and ids.get(r["contact"]):
            body = {"contact_id": ids[r["contact"]], "title": r["title"], "initial_date": r["initial_date"],
                    "frequency_type": r["frequency_type"], "frequency_number": r["frequency_number"], "user_id": r["owner"]}
            extra += bool(_ok(*api.call("POST", "mem0", "/v1/crm/reminders", body), "a reminder"))
    return (f"{len(created)} new contacts, {extra} notes, interactions and yearly birthday reminders "
            "(there is no relations route: the relation is written in each contact's note)")


def seed_calendar(api, world, say):
    made = 0
    for e in world["calendar"]:
        body = {k: e[k] for k in ("summary", "start", "end", "all_day", "location", "description", "rrule", "alarm_minutes", "uid") if k in e}
        body["user_id"] = e["owner"]
        st, res = api.call("POST", "mem0", "/v1/calendar/events", body)
        if st == 409:                       # `calendar.uid_exists`: the event is already there
            continue
        made += bool(_ok(st, res, "creating an event"))
    return f"{made} new events (birthdays are yearly all-day events; the weekly dinner and bins recur)"


def _rows(body, key):
    """The rows of a list answer: under `key`, or under `results` / `items` (the history list says `results`: read live)."""
    rows = (body.get(key) or body.get("results") or body.get("items")) if isinstance(body, dict) else body
    return [r for r in (rows or []) if isinstance(r, dict)]


def seed_notes(api, world, say):
    made = 0
    for uid in world["people"]:
        with Person(api, uid) as me:
            st, body = me.call("GET", "/v1/notes")
            if st in GONE or st in (403, 409):
                raise Skip(f"notes are not available for the demo accounts (HTTP {st})")
            have = {r.get("title") for r in _rows(need(st, body, "listing notes"), "notes")}
            for n in (x for x in world["notes"] if x["owner"] == uid):
                if n["title"] in have:
                    continue
                body = {"title": n["title"], "content": n["content"], "category": n["category"],
                        "favorite": n["favorite"], "modified": n["modified"]}
                made += bool(_ok(*me.call("POST", "/v1/notes", body), "creating a note"))
    return f"{made} new notes"


def seed_chats(api, world, say):
    made = 0
    for uid in world["people"]:
        with Person(api, uid) as me:
            st, body = me.call("GET", "/v1/history/conversations")
            if st in GONE or st in (403, 409):
                raise Skip(f"chat history is not available for the demo accounts (HTTP {st})")
            have = {r.get("title") for r in _rows(need(st, body, "listing conversations"), "conversations")}
            for c in (x for x in world["chats"] if x["owner"] == uid):
                if c["title"] in have:
                    continue
                conv = need(*me.call("POST", "/v1/history/conversations", {"title": c["title"]}), "creating a conversation")
                cid = ((conv or {}).get("conversation") or conv or {}).get("id")
                if not cid:
                    raise Stop("a conversation was created without an id")
                need(*me.call("POST", f"/v1/history/conversations/{q(cid)}/offline-turns", {"messages": c["messages"]}),
                     "adding the turns")
                made += 1
    return f"{made} new conversations (the turns are stored as written: no model call)"


def _wait_phase(me, jid, phase, tries=180):
    import time
    for _ in range(tries):
        body = need(*me.call("GET", f"/v1/mail/import/uploads/{q(jid)}"), "following the import")
        if body.get("phase") == phase:
            return body.get("confirm_token", "")
        if body.get("phase") in ("failed", "canceled"):
            raise Stop(f"the mail import ended in phase {body.get('phase')}")
        time.sleep(1)
    raise Stop(f"the mail import did not reach '{phase}' in time")


def seed_mail(api, world, say):
    made = 0
    for uid in world["people"]:
        mbox = world["mail"][uid]
        with Person(api, uid) as me:
            st, body = me.call("GET", "/v1/mail/import")
            if st in GONE or st in (403, 409):
                raise Skip(f"mail import is off (MAIL_CLIENT_ENABLED and MAIL_IMPORT_ENABLED): HTTP {st}")
            info = need(st, body, "the mail import overview")
            st, boxes = me.call("GET", "/v1/mail/mailboxes")
            if st == 200 and any(isinstance(b, dict) and b.get("kind") == "file" for b in _rows(boxes, "mailboxes")):
                continue          # the archive is there: an import would add a second one (new dates, new ids)
            chunk = int(((info.get("limits") or {}).get("chunk_bytes")) or 1_000_000)
            job = need(*me.call("POST", "/v1/mail/import/uploads", {"filename": "demo.mbox", "size": len(mbox)}), "opening the upload")
            jid = job.get("id") or job.get("upload")
            off = 0
            while off < len(mbox):
                part = mbox[off:off + chunk]
                need(*me.call("PUT", f"/v1/mail/import/uploads/{q(jid)}/chunk?offset={off}", raw=part), "uploading a chunk")
                off += len(part)
            need(*me.call("POST", f"/v1/mail/import/uploads/{q(jid)}/plan", {"keep_raw": True}), "planning the import")
            tok = _wait_phase(me, jid, "planned")
            need(*me.call("POST", f"/v1/mail/import/uploads/{q(jid)}/start",
                          {"confirm_token": tok, "label": f"Demo archive ({uid[5:].capitalize()})"}), "starting the import")
            _wait_phase(me, jid, "done")
            made += 1
    return f"{made} new mail archives imported from invented mbox files (read-only 'file' mailboxes; a person who has one is skipped)"


RUNNERS = {"tasks": seed_tasks, "contacts": seed_contacts, "calendar": seed_calendar, "notes": seed_notes,
           "chats": seed_chats, "mail": seed_mail}


def export_world(world, out):
    """The parts that have no server-side write route (a files tree, finance statements, calls and threads) as plain
    files. scripts/demo-seed-files.py and scripts/demo-seed-finance.py load them; the phone part is for screenshots."""
    base = os.path.abspath(out)
    n = 0
    for space, files in world["files"]["spaces"].items():
        for rel, data in files.items():
            dest = os.path.abspath(os.path.join(base, "files", space, rel))
            if not dest.startswith(base + os.sep):
                raise Stop("refusing a path outside the export folder")
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with open(dest, "wb") as f:
                f.write(data)
            n += 1
    os.makedirs(os.path.join(base, "finance"), exist_ok=True)
    for key, text in world["finance"]["csv"].items():
        with open(os.path.join(base, "finance", key + ".csv"), "w", encoding="utf-8") as f:
            f.write(text)
        n += 1
    os.makedirs(os.path.join(base, "phone"), exist_ok=True)
    with open(os.path.join(base, "phone", "phone.json"), "w", encoding="utf-8") as f:
        json.dump(world["phone"], f, indent=2)
    return n + 1


def seed_modules(api, modules, anchor, export_dir, say, reviewer=False):
    """Run the chosen modules. Returns how many FAILED (a module this install does not run is a skip, not a failure)."""
    wanted = [m for m in modules if m in RUNNERS]
    if not wanted and not export_dir:
        return 0
    try:
        world = _world(anchor, reviewer)
    except Skip as e:
        say(f"the other modules are skipped: {e}", warn=True)
        return 0
    failed = 0
    for m in wanted:
        try:
            say(f"{m}: {RUNNERS[m](api, world, say)}")
        except Skip as e:
            say(f"{m}: skipped, {clean(e)}")
        except Stop as e:
            say(f"{m}: FAILED, {clean(e)}", warn=True)
            failed += 1
    if export_dir:
        say(f"export: {export_world(world, export_dir)} files under {export_dir} (files tree, finance statements, phone)")
    return failed


def reset_modules(api, modules, dry_run, say, reviewer=False):
    """Remove what the module seeders made, by title / uid (never by guess). Contacts and mail archives have no
    delete route: the nightly job wipes their volumes (docs/operate/demo-server.md)."""
    try:
        world = _world(None, reviewer)
    except Skip as e:
        say(f"the other modules are not reset: {e}", warn=True)
        return
    if "tasks" in modules:
        gone = 0
        for uid in world["people"] + [FAMILY]:
            st, body = api.call("GET", "mem0", f"/v1/tasks/?user_id={q(uid)}&done=all")
            if st != 200 or not isinstance(body, dict):
                continue
            titles = {t["title"] for t in world["tasks"]}
            for x in body.get("tasks") or []:
                if x.get("title") in titles and x.get("id"):
                    gone += 1
                    if not dry_run:
                        api.call("DELETE", "mem0", f"/v1/tasks/{q(x['id'])}?user_id={q(uid)}")
        say(f"tasks: {gone} {'would be ' if dry_run else ''}removed")
    if "calendar" in modules:
        gone = 0
        for e in world["calendar"]:
            gone += 1
            if not dry_run:
                api.call("DELETE", "mem0", f"/v1/calendar/events/{q(e['uid'])}?user_id={q(e['owner'])}")
        say(f"calendar: {gone} events {'would be ' if dry_run else ''}removed")
    for uid in world["people"]:
        if dry_run or not ({"notes", "chats"} & set(modules)):
            break
        try:
            with Person(api, uid) as me:
                if "notes" in modules:
                    st, body = me.call("GET", "/v1/notes")
                    titles = {n["title"] for n in world["notes"] if n["owner"] == uid}
                    for r in _rows(body, "notes") if st == 200 else []:
                        if r.get("title") in titles and not dry_run:
                            me.call("DELETE", f"/v1/notes/{q(r['id'])}")
                if "chats" in modules:
                    st, body = me.call("GET", "/v1/history/conversations")
                    titles = {c["title"] for c in world["chats"] if c["owner"] == uid}
                    for r in _rows(body, "conversations") if st == 200 else []:
                        if r.get("title") in titles and not dry_run:
                            me.call("DELETE", f"/v1/history/conversations/{q(r['id'])}")
        except Skip:
            pass
    say("notes and chats: removed by title; contacts and mail archives have no delete route (volume wipe, see the runbook)")


def _say(msg, quiet=False, warn=False):
    if quiet:
        return
    print(("    !! " if warn else "    ") + msg if msg else "")


def seed(api, force=False, dry_run=False, say=None, modules=None, anchor=None, export_dir=None):
    say = say or _say
    modules = list(MODULES if modules is None else modules)
    users = list_users(api)
    check_demo_accounts(api, users)
    others = real_data_of_others(api, users)
    if others and not force:
        raise Stop(f"this install already holds data in {others} other account(s). The demo is for an empty "
                   "install or a separate demo instance. To add the demo anyway (it only ever touches the "
                   "demo accounts), run again with --force-demo.", 2)
    if dry_run:
        say(f"dry run: would create {len(USERS)} accounts, index {len(DOCS)} documents, "
            f"write {len(MEMORIES)} memories and {len(JOURNAL)} journal entries, then run the modules: {', '.join(modules)}")
        return 0
    ensure_users(api, users, say)
    rv = reviewer_present(users)
    ingest_docs(api, say, rv)
    add_memories(api, say, anchor, rv)
    ok = verify(api, say)
    if seed_modules(api, modules, anchor, export_dir, say, rv):
        ok = False
    say("")
    say("Try it, in the terminal (the search of each person's own scope, with its sources):")
    for who, question, why in QUESTIONS:
        for w in ("alice", "bob") if who == "both" else (who,):
            say(f"  ./install.sh --demo-ask {w} \"{question}\"   # {why}")
    return 0 if ok else 1


# ── reset ───────────────────────────────────────────────────────────────────

def reset(api, dry_run=False, say=None, modules=None):
    say = say or _say
    users = list_users(api)
    check_demo_accounts(api, users)
    present = [u for u in users if u["user_id"] in DEMO_IDS]
    if not present:
        say("nothing to remove: no demo accounts")
        return 0
    # the modules first: their routes need the accounts still active
    reset_modules(api, list(MODULES if modules is None else modules), dry_run, say, reviewer_present(users))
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
    ap.add_argument("--modules", default="brain",
                    help="comma list of: " + ", ".join(MODULES) + ", or `all` (default brain, what `./install.sh --demo` seeds and "
                         "`--demo-reset` can fully remove; the demo server passes `all`; a module whose backend is absent is skipped)")
    ap.add_argument("--anchor", help="YYYY-MM-DD: the day the data is dated around (default today; tests pin it)")
    ap.add_argument("--export-dir", help="also write the files tree, the finance statements and the phone data here")
    args = ap.parse_args(argv)
    modules = MODULES if args.modules == "all" else [m.strip() for m in args.modules.split(",") if m.strip()]
    bad = [m for m in modules if m not in MODULES]
    if bad:
        ap.error("unknown module(s): " + ", ".join(bad))
    anchor = datetime.date.fromisoformat(args.anchor) if args.anchor else None

    say = _say
    try:
        api = api or Api()
        if args.command == "status":
            return status(api, say)
        if args.command == "reset":
            return reset(api, args.dry_run, say, modules)
        if args.command == "ask":
            return ask(api, (args.words or [""])[0], " ".join(args.words[1:]), say)
        return seed(api, args.force_demo, args.dry_run, say, modules, anchor, args.export_dir)
    except Stop as e:
        print("    STOP: " + clean(e))
        return e.code
    except Exception as e:  # noqa: BLE001 - one readable line, never a traceback with the environment
        print(f"    STOP: {type(e).__name__}: {clean(e)}")
        return 1


if __name__ == "__main__":
    # `python - seed < demo-seed.py` puts `-` in argv[0]; the arguments after it are ours.
    sys.exit(main(sys.argv[1:]))
