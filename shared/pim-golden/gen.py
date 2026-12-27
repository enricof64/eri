#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Regenerate expected.json from the PYTHON ORACLE: the route functions of eri-brain-api (`brain_api/crm.py`,
`brain_api/calendar.py`) run against an invented dataset (dataset.json) and a fake of the external service they proxy today.
The native PIM backend (docs/dev/eri-pim.md) must give the SAME answers, projected on the fields the consumers read
(docs/dev/eri-pim-contract.md, section 3). Run from anywhere:

    python3 shared/pim-golden/gen.py [--check]

`--check` fails when the oracle no longer produces the committed file (CI, tests.yml). Invented data only.

What is FROZEN, so the file is the same on every machine:
  * `today` is 2026-12-23 unless a step says otherwise (`datetime.date.today()` is patched while a step runs);
  * the container zone is +01:00 (`calendar._cal_local_tz` is pinned) and every calendar step gives explicit bounds;
  * the stale-while-revalidate cache lives for the whole run (steps are ordered and share one evolving dataset), so a write
    that forgets to drop the cache shows up as a stale read in a later step;
  * the person-scope guard (`identity._guard_service`) and the CalDAV source resolution are replaced by a stub: who may read
    whose agenda is the business of shared/authz-golden, not of this file.

What it does NOT cover: expansion of recurrences (done by the server, not by this code: a recurring series is given here as
its instances, and the Rust core tests expansion on its own) and the iCalendar text itself (the codec corpus of
rust/crates/eri-pim-core covers it).

Per-step normalisation: every response is projected on the consumer field set (PROJECTIONS). Ids are the integers the
callers store; `uid`s are opaque strings; nothing else is rewritten.
"""
import asyncio
import copy
import datetime as _dt
import json
import os
import re
import sys
import types
from urllib.parse import parse_qsl, urlsplit

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path[:0] = [os.path.join(ROOT, "eri-brain-api"), os.path.join(ROOT, "packages"), os.path.join(ROOT, "shared")]

from fastapi import HTTPException  # noqa: E402
from brain_api import calendar as cal  # noqa: E402
from brain_api import crm  # noqa: E402
from brain_api import swr  # noqa: E402
from brain_api.models import CalendarEventCreate, CalendarEventUpdate  # noqa: E402

DS = json.load(open(os.path.join(HERE, "dataset.json"), encoding="utf-8"))
CASES = json.load(open(os.path.join(HERE, "cases.json"), encoding="utf-8"))
OFFSET = _dt.timezone(_dt.timedelta(hours=1))
EXT_URL = "https://crm.example.test"

# ── the one place that names the module attributes of the external connector ────────────────────────────────────────────
# crm.py keeps the connector's owner, token and base URL in module constants whose names carry the connector's own name.
# They are found by SUFFIX so that no file of this folder spells that name.
_ATTR = {suffix: next(a for a in vars(crm) if a.endswith(suffix) and a.isupper() and a != "DEFAULT_USER")
         for suffix in ("_OWNER", "_URL")}
_ATTR["_token_for"] = next(a for a in vars(crm) if a.endswith("_token_for"))

# ── PROJECTIONS: the fields of each answer that a consumer reads (docs/dev/eri-pim-contract.md section 3) ───────────────
CONTACT = {"id": 1, "complete_name": 1, "first_name": 1, "last_name": 1, "nickname": 1, "description": 1, "is_dead": 1,
           "information": {"career": {"job": 1, "company": 1}, "dates": {"birthdate": {"date": 1, "is_year_unknown": 1, "age": 1}}, "gender": 1,
                           "relationships": 1}}
PROJECTIONS = {
    "contacts.list": {"total": 1, "contacts": [{"id": 1, "name": 1, "complete_name": 1, "first_name": 1, "last_name": 1,
                                                "job": 1, "company": 1, "description": 1, "last_updated": 1}]},
    "contacts.get": {"contact": CONTACT, "fields": [{"type": 1, "label": 1, "value": 1}],
                     "addresses": [{"street": 1, "city": 1, "postal_code": 1, "province": 1, "country": 1}],
                     "activities": [{"id": 1, "summary": 1, "description": 1, "happened_at": 1}],
                     "notes": [{"id": 1, "body": 1, "created_at": 1, "updated_at": 1,
                                "fact": {"fact_id": 1, "tags": 1, "source": 1, "date": 1, "manual": 1, "text": 1}}],
                     "notes_error": 1,
                     "reminders": [{"id": 1, "title": 1, "initial_date": 1, "next_expected_date": 1, "frequency_type": 1}],
                     "tags": 1},
    "contacts.write": CONTACT,
    "notes.add": {"id": 1, "body": 1},
    "notes.patch": {"id": 1, "body": 1, "fact_id": 1},
    "activities.add": {"id": 1, "summary": 1, "description": 1, "happened_at": 1},
    "reminders.add": {"id": 1, "title": 1, "initial_date": 1, "frequency_type": 1},
    "calendar.event": {"uid": 1, "calendar": 1, "summary": 1, "start": 1, "end": 1, "all_day": 1, "location": 1,
                       "description": 1, "transparent": 1, "owner": 1},
}


def project(v, spec):
    if spec == 1 or spec is None:
        return v
    if isinstance(spec, list):
        return [project(x, spec[0]) for x in (v or [])]
    if isinstance(spec, dict):
        if not isinstance(v, dict):
            return v
        return {k: project(v[k], s) for k, s in spec.items() if k in v}
    return v


# ── the fake external connector ─────────────────────────────────────────────────────────────────────────────────────────
class World:
    def __init__(self):
        self.contacts = {c["id"]: copy.deepcopy(c) for c in DS["contacts"]}
        self.notes = {int(k): copy.deepcopy(v) for k, v in DS["notes"].items()}
        self.acts = {int(k): copy.deepcopy(v) for k, v in DS["activities"].items()}
        self.rems = copy.deepcopy(DS["reminders"])
        self.next = {"contact": 100, "note": 100, "act": 100, "rem": 100, "field": 100}
        self.fail_notes = False

    def native(self, c):
        nick = f" ({c['nickname']})" if c.get("nickname") else ""
        rel = {}
        for r in c.get("relationships") or []:
            rel.setdefault(r["kind"], {"contacts": []})["contacts"].append(
                {"relationship": {"name": r["kind"]}, "contact": {"complete_name": r["name"]}})
        bd = c.get("birthdate")
        return {
            "id": c["id"], "complete_name": f"{c['first_name']} {c['last_name']}".strip() + nick,
            "first_name": c["first_name"], "last_name": c["last_name"] or None, "nickname": c.get("nickname") or None,
            "description": c.get("description") or None, "is_dead": False, "updated_at": c["updated_at"],
            "information": {"career": {"job": c.get("job") or None, "company": c.get("company") or None},
                            "dates": {"birthdate": {"date": (bd + "T00:00:00Z") if bd else None, "is_year_unknown": False,
                                      "age": (2026 - int(bd[:4])) if bd else None}},
                            "gender": "Unknown", "relationships": rel},
            "addresses": [{"street": a.get("street"), "city": a.get("city"), "postal_code": a.get("postal_code"),
                           "province": None, "country": {"name": a.get("country")}} for a in c.get("addresses") or []],
            "tags": [{"id": 1000 + i, "name": t, "name_slug": t} for i, t in enumerate(c.get("tags") or [])],
            "contactFields": self.fields(c),
        }

    def fields(self, c):
        out = [{"contact_field_type": {"type": "phone", "name": "Phone"}, "content": p} for p in c.get("phones") or []]
        out += [{"contact_field_type": {"type": "email", "name": "Email"}, "content": e} for e in c.get("emails") or []]
        return out


class Resp:
    def __init__(self, data=None, status=200, meta=None):
        self.status_code = status
        self._j = {"data": data} if meta is None else {"data": data, "meta": meta}
        self.text = json.dumps(self._j)[:200]

    def json(self):
        return self._j

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


def page(rows, q):
    cap = DS["page_cap"]
    per = min(int(q.get("limit", 15)), cap)
    p = int(q.get("page", 1))
    last = max(1, -(-len(rows) // per))
    return Resp(rows[(p - 1) * per:p * per], meta={"total": len(rows), "last_page": last, "current_page": p})


class Client:
    world: World = None

    def __init__(self, *a, **k): ...
    async def __aenter__(self): return self
    async def __aexit__(self, *a): return False

    async def get(self, url, params=None, headers=None):
        return self._do("GET", url, params, None)

    async def post(self, url, json=None, headers=None):
        return self._do("POST", url, None, json)

    async def put(self, url, json=None, headers=None):
        return self._do("PUT", url, None, json)

    async def delete(self, url, headers=None):
        return self._do("DELETE", url, None, None)

    def _do(self, method, url, params, body):
        w = Client.world
        u = urlsplit(url)
        q = dict(parse_qsl(u.query))
        q.update({k: str(v) for k, v in (params or {}).items()})
        path = u.path
        m = re.fullmatch(r"/api/contacts/(\d+)(?:/(\w+))?", path)
        if path == "/api/contacts" and method == "GET":
            rows = [w.native(c) for c in w.contacts.values()]
            if q.get("query"):
                rows = [r for r in rows if q["query"].lower() in r["complete_name"].lower()]
            return page(rows, q)
        if path == "/api/contacts" and method == "POST":
            return self._save_contact(None, body)
        if m and not m.group(2) and method == "GET":
            c = w.contacts.get(int(m.group(1)))
            return Resp(w.native(c)) if c else Resp(None, 404)
        if m and not m.group(2) and method == "PUT":
            return self._save_contact(int(m.group(1)), body)
        if m and m.group(2) == "notes":
            if w.fail_notes:
                raise RuntimeError("boom")
            return page(sorted(w.notes.get(int(m.group(1)), []), key=lambda n: n["created_at"]), q)
        if m and m.group(2) == "activities":
            return page(w.acts.get(int(m.group(1)), []), q)
        if m and m.group(2) == "contactfields":
            c = w.contacts[int(m.group(1))]
            return page(w.fields(c), q)
        if m and m.group(2) == "reminders":
            return page([r for r in w.rems if r["contact_id"] == int(m.group(1))], q)
        if m and m.group(2) == "setTags":
            c = w.contacts[int(m.group(1))]
            for t in body["tags"]:
                if t not in c["tags"]:
                    c["tags"].append(t)
            return Resp(w.native(c))
        if m and m.group(2) == "unsetTag":
            c = w.contacts[int(m.group(1))]
            names = {1000 + i: t for i, t in enumerate(c["tags"])}
            c["tags"] = [t for i, t in names.items() if i not in body["tags"]]
            return Resp(w.native(c))
        if path == "/api/tags":
            names = sorted({t for c in w.contacts.values() for t in c["tags"]})
            # ids are the ones `native` hands out: position in the contact's own tag list is not global, so list by name
            return Resp([{"id": 1000 + i, "name": t, "name_slug": t}
                         for c in w.contacts.values() for i, t in enumerate(c["tags"]) if t in names])
        if path == "/api/genders":
            return Resp([{"id": 1, "name": "Woman"}, {"id": 2, "name": "Man"}])
        if path == "/api/contactfieldtypes":
            return Resp([{"id": 1, "type": "email", "name": "Email"}, {"id": 2, "type": "phone", "name": "Phone"}])
        if path == "/api/contactfields" and method == "POST":
            c = w.contacts[body["contact_id"]]
            key = "emails" if body["contact_field_type_id"] == 1 else "phones"
            c[key].append(body["data"])
            return Resp({"id": 1})
        if path == "/api/notes" and method == "POST":
            w.next["note"] += 1
            n = {"id": w.next["note"], "body": body["body"], "created_at": "2026-12-23T08:00:00Z",
                 "updated_at": "2026-12-23T08:00:00Z"}
            w.notes.setdefault(body["contact_id"], []).append(n)
            return Resp({**n, "contact": {"id": body["contact_id"]}})
        m = re.fullmatch(r"/api/notes/(\d+)", path)
        if m:
            nid = int(m.group(1))
            hit = next(((cid, n) for cid, ns in w.notes.items() for n in ns if n["id"] == nid), None)
            if not hit:
                return Resp(None, 404)
            cid, n = hit
            if method == "GET":
                return Resp({**n, "contact": {"id": cid}, "is_favorited": False})
            if method == "PUT":
                n["body"] = body["body"]
                n["updated_at"] = "2026-12-23T08:00:00Z"
                return Resp({**n, "contact": {"id": cid}})
            if method == "DELETE":
                w.notes[cid] = [x for x in w.notes[cid] if x["id"] != nid]
                return Resp({"deleted": True})
        if path == "/api/activities" and method == "POST":
            w.next["act"] += 1
            a = {"id": w.next["act"], "summary": body["summary"], "description": body["description"],
                 "happened_at": body["happened_at"]}
            for cid in body["contacts"]:
                w.acts.setdefault(cid, []).append(a)
            return Resp(a)
        m = re.fullmatch(r"/api/activities/(\d+)", path)
        if m and method == "DELETE":
            aid = int(m.group(1))
            found = False
            for cid in w.acts:
                before = len(w.acts[cid])
                w.acts[cid] = [a for a in w.acts[cid] if a["id"] != aid]
                found = found or len(w.acts[cid]) != before
            return Resp({"deleted": True}) if found else Resp(None, 404)
        if path == "/api/reminders" and method == "POST":
            w.next["rem"] += 1
            r = {"id": w.next["rem"], "contact_id": body["contact_id"], "title": body["title"],
                 "initial_date": body["initial_date"], "next_expected_date": body["initial_date"],
                 "frequency_type": body["frequency_type"]}
            w.rems.append(r)
            return Resp(r)
        if path == "/api/reminders" and method == "GET":
            rows = [{**r, "contact": {"id": r["contact_id"], "complete_name": w.native(w.contacts[r["contact_id"]])["complete_name"]}}
                    for r in w.rems]
            return page(rows, q)
        raise AssertionError(f"the fake connector has no route {method} {path}")

    def _save_contact(self, cid, body):
        w = Client.world
        if cid is None:
            w.next["contact"] += 1
            cid = 7 if 7 not in w.contacts else w.next["contact"]
            c = {"id": cid, "first_name": "", "last_name": "", "nickname": "", "description": "", "job": "", "company": "",
                 "birthdate": None, "tags": [], "phones": [], "emails": [], "addresses": [], "relationships": [],
                 "updated_at": "2026-12-23T08:00:00Z"}
            w.contacts[cid] = c
        c = w.contacts[cid]
        for k in ("first_name", "last_name", "nickname", "description"):
            if k in body:
                c[k] = body[k] or ""
        if body.get("is_birthdate_known"):
            c["birthdate"] = f"{body['birthdate_year']:04d}-{body['birthdate_month']:02d}-{body['birthdate_day']:02d}"
        elif "is_birthdate_known" in body:
            c["birthdate"] = None
        c["updated_at"] = "2026-12-23T08:00:00Z"
        return Resp(w.native(c))


# ── the fake CalDAV side ────────────────────────────────────────────────────────────────────────────────────────────────
class Prop:
    def __init__(self, dt=None, text=None):
        self.dt, self.text = dt, text

    def __str__(self):
        return self.text if self.text is not None else str(self.dt)


class Comp(dict):
    def add(self, key, val):
        self[key] = Prop(dt=val) if key in ("DTSTART", "DTEND") else Prop(text=str(val))

    def add_component(self, c):
        pass


def when(s):
    if len(s) <= 10:
        return _dt.date.fromisoformat(s)
    return _dt.datetime.fromisoformat(s)


def comp_of(e):
    c = Comp(UID=Prop(text=e["uid"]), SUMMARY=Prop(text=e["summary"]), DTSTART=Prop(dt=when(e["start"])),
             DTEND=Prop(dt=when(e["end"])))
    for k, f in (("LOCATION", "location"), ("DESCRIPTION", "description")):
        if e.get(f):
            c[k] = Prop(text=e[f])
    if e.get("transparent"):
        c["TRANSP"] = Prop(text="TRANSPARENT")
    return c


def as_dt(v):
    if isinstance(v, _dt.datetime):
        return v if v.tzinfo else v.replace(tzinfo=OFFSET)
    return _dt.datetime(v.year, v.month, v.day, tzinfo=OFFSET)


class FakeEvent:
    def __init__(self, calendar, comp):
        self.calendar, self.icalendar_component = calendar, comp
        self.icalendar_instance = types.SimpleNamespace(walk=lambda name: [comp])

    def save(self):
        if not self.calendar.writable and self.calendar.writable is not None:
            raise self.calendar.Auth("403 Forbidden")
        return self

    def delete(self):
        self.calendar.events = [c for c in self.calendar.events if str(c["UID"]) != str(self.icalendar_component["UID"])]


class FakeCal:
    counter = 0

    class Auth(Exception):
        pass

    def __init__(self, owner, spec):
        self.name, self.spec, self.owner = spec["name"], spec, owner
        self.writable = spec["writable"]
        self.url = f"https://dav.example.test/{owner}/{spec['name'].lower()}/"
        self.events = [comp_of(e) for e in spec["events"]]
        FakeCal.Auth.__name__ = "AuthorizationError"

    def search(self, start=None, end=None, event=True, expand=True):
        if self.spec.get("fail"):
            raise RuntimeError(self.spec["fail"])
        out = []
        for c in self.events:
            s, e = as_dt(c["DTSTART"].dt), as_dt(c["DTEND"].dt)
            if s < end and e > start:
                out.append(FakeEvent(self, c))
        return out

    def event_by_uid(self, uid):
        for c in self.events:
            if str(c["UID"]) == uid:
                return FakeEvent(self, c)
        raise KeyError(uid)

    def save_event(self, **kw):
        if WRITE_FAIL:
            raise RuntimeError("boom")
        if self.writable is False:
            raise FakeCal.Auth("403 Forbidden")
        if kw.get("no_overwrite") and any(str(c["UID"]) == kw.get("uid") for c in self.events):
            class ConsistencyError(Exception):
                pass
            raise ConsistencyError("no_overwrite flag was set, but object already exists")
        FakeCal.counter += 1
        c = Comp(UID=Prop(text=kw.get("uid") or f"gen-{FakeCal.counter}"), SUMMARY=Prop(text=kw["summary"]),
                 DTSTART=Prop(dt=kw["dtstart"]), DTEND=Prop(dt=kw["dtend"]))
        for k, f in (("LOCATION", "location"), ("DESCRIPTION", "description"), ("TRANSP", "transp")):
            if kw.get(f):
                c[k] = Prop(text=kw[f])
        self.events.append(c)
        return FakeEvent(self, c)


# ── run ─────────────────────────────────────────────────────────────────────────────────────────────────────────────────
WRITE_FAIL = False
CALS = {}


_UNDO = []
_SALT = []     # [CRM_FACT_SALT as found]: a salted fact id would differ per machine, so it is off while the oracle runs


def _patch(obj, name, val):
    _UNDO.append((obj, name, getattr(obj, name)))
    setattr(obj, name, val)


def setup():
    CALS.clear()
    for owner, cals in DS["calendars"].items():
        CALS[owner] = [FakeCal(owner, spec) for spec in cals]
    _SALT.append(os.environ.pop("CRM_FACT_SALT", None))
    swr.CACHE.clear()
    swr._INFLIGHT.clear()
    _patch(cal, "_cal_local_tz", lambda: OFFSET)
    _patch(cal, "norm_user", lambda u: (u or "").strip().lower())
    _patch(cal, "_cal_only", lambda owner: None)
    _patch(cal, "_caldav_sources", lambda user_id: [(o, ("https://dav.example.test", o, "x")) for o in CALS])
    _patch(cal, "_caldav_calendars", lambda creds=None, only=None: CALS[creds[1]])
    _patch(cal, "_caldav_access", lambda creds, only=None: {
        cal._href_key(c.url): (c.writable, c.spec["why"]) for c in CALS[creds[1]]})
    _patch(crm, "_guard_scope", lambda act, u: (u or "").strip().lower())
    _patch(crm, _ATTR["_token_for"], lambda u: "tok" if (u or "") in ("alice", "bob") else "")
    _patch(crm, _ATTR["_OWNER"], DS["owner"])
    _patch(crm, _ATTR["_URL"], EXT_URL)
    _patch(crm.httpx, "AsyncClient", Client)


def teardown():
    while _UNDO:
        obj, name, old = _UNDO.pop()
        setattr(obj, name, old)
    if _SALT:
        old_salt = _SALT.pop()
        if old_salt is not None:
            os.environ["CRM_FACT_SALT"] = old_salt
    swr.CACHE.clear()
    swr._INFLIGHT.clear()


class FrozenDate(_dt.date):
    frozen = _dt.date(2026, 12, 23)

    @classmethod
    def today(cls):
        return cls.frozen


def run_step(step, world):
    global WRITE_FAIL
    r = step["request"]
    method, path, q, body = r["method"], r["path"], r.get("query") or {}, r.get("body") or {}
    # the oracle's caller is a signed-in person: the sensitive-note rule asks "is a person asking?" as well as "whose CRM?"
    act = types.SimpleNamespace(space=object() if step["actor"]["space"] else None, via="oidc", impersonator="", service=False)
    Client.world = world
    world.fail_notes = bool(step.get("fail_notes"))
    WRITE_FAIL = bool(step.get("fail_write"))
    real = _dt.date
    FrozenDate.frozen = _dt.date.fromisoformat(step.get("today") or "2026-12-23")
    _dt.date = FrozenDate
    try:
        return dispatch(method, path, q, body, act)
    except HTTPException as e:
        return {"status": e.status_code, "error_code": (e.headers or {}).get("X-Error-Code"), "detail": e.detail}
    finally:
        _dt.date = real
        world.fail_notes = False
        WRITE_FAIL = False


def ok(spec, data):
    return {"status": 200, "body": project(data, PROJECTIONS[spec])}


def run(coro):
    return asyncio.run(coro)


def dispatch(method, path, q, body, act):
    u = q.get("user_id", "")
    # ----- crm
    if (method, path) == ("GET", "/v1/crm/contacts"):
        return ok("contacts.list", run(crm.crm_list_contacts(query=q.get("query", ""), limit=q.get("limit", 0), user_id=u, act=act)))
    m = re.fullmatch(r"/v1/crm/contacts/(\d+)", path)
    if m and method == "GET":
        return ok("contacts.get", run(crm.crm_get_contact(int(m.group(1)), user_id=u,
                                                         include_sensitive=bool(q.get("include_sensitive")), act=act)))
    if m and method == "PATCH":
        return ok("contacts.write", run(crm.crm_update_contact(int(m.group(1)), crm.CrmContactUpdate(**body), act=act)))
    if (method, path) == ("POST", "/v1/crm/contacts"):
        return ok("contacts.write", run(crm.crm_create_contact(crm.CrmContactCreate(**body), act=act)))
    if (method, path) == ("POST", "/v1/crm/notes"):
        return ok("notes.add", run(crm.crm_add_note(crm.CrmNote(**body), act=act)))
    m = re.fullmatch(r"/v1/crm/notes/(\d+)", path)
    if m and method == "PATCH":
        return ok("notes.patch", run(crm.crm_patch_note(int(m.group(1)), crm.CrmNotePatch(**body), act=act)))
    if m and method == "DELETE":
        return {"status": 200, "body": run(crm.crm_delete_note(int(m.group(1)), user_id=u, act=act))}
    if (method, path) == ("POST", "/v1/crm/activities"):
        return ok("activities.add", run(crm.crm_add_activity(crm.CrmActivity(**body), act=act)))
    m = re.fullmatch(r"/v1/crm/activities/(\d+)", path)
    if m and method == "DELETE":
        return {"status": 200, "body": run(crm.crm_delete_activity(int(m.group(1)), user_id=u, act=act))}
    if (method, path) == ("GET", "/v1/crm/phone-index"):
        return {"status": 200, "body": run(crm.crm_phone_index(user_id=u, act=act))}
    if (method, path) == ("GET", "/v1/crm/birthdays-today"):
        kw = {"tag": q["tag"]} if "tag" in q else {}
        return {"status": 200, "body": run(crm.crm_birthdays_today(user_id=u, act=act, **kw))}
    m = re.fullmatch(r"/v1/crm/contacts/(\d+)/birthday-notify", path)
    if m:
        return {"status": 200, "body": run(crm.crm_birthday_notify(int(m.group(1)), crm.CrmBirthdayNotify(**body), act=act))}
    if (method, path) == ("POST", "/v1/crm/reminders"):
        return ok("reminders.add", run(crm.crm_add_reminder(crm.CrmReminder(**body), act=act)))
    if (method, path) == ("GET", "/v1/crm/reminders"):
        return {"status": 200, "body": run(crm.crm_list_reminders(user_id=u, days=int(q.get("days", 30)), act=act))}
    # ----- calendar
    if (method, path) == ("GET", "/v1/calendar/calendars"):
        d = cal.calendar_list_calendars(user_id=u)
        return {"status": 200, "body": {"calendars": [{k: c[k] for k in ("name", "owner", "writable", "read_only_reason")}
                                                      for c in d["calendars"]]}}
    if (method, path) == ("GET", "/v1/calendar/events"):
        d = cal.calendar_list_events(start=q.get("start"), end=q.get("end"), calendar=q.get("calendar"), user_id=u,
                                     calendar_owner=q.get("calendar_owner"))
        d = {**d, "events": [project(e, PROJECTIONS["calendar.event"]) for e in d["events"]]}
        return {"status": 200, "body": d}
    if (method, path) == ("POST", "/v1/calendar/events"):
        return ok("calendar.event", cal.calendar_create_event(CalendarEventCreate(**body)))
    m = re.fullmatch(r"/v1/calendar/events/([^/]+)", path)
    if m and method == "GET":
        return ok("calendar.event", cal.calendar_get_event(m.group(1), user_id=u))
    if m and method == "PATCH":
        return ok("calendar.event", cal.calendar_update_event(m.group(1), CalendarEventUpdate(**body)))
    if m and method == "DELETE":
        return {"status": 200, "body": cal.calendar_delete_event(m.group(1), user_id=u)}
    raise AssertionError(f"no oracle route for {method} {path}")


def build():
    """The whole run, as the JSON-able answer. Everything it patches is put back, so a test suite can call it."""
    setup()
    try:
        world = World()
        steps = []
        for st in CASES["steps"]:
            res = run_step(st, world)
            steps.append({"name": st["name"], "response": res})
        return {"version": 1, "steps": steps}
    finally:
        teardown()


def render():
    return json.dumps(build(), indent=1, ensure_ascii=False, sort_keys=True) + "\n"


def render_facts():
    return json.dumps(facts_vectors(), indent=1, ensure_ascii=False, sort_keys=True) + "\n"


def facts_vectors():
    """Vectors of `packages/brain_core/crm_facts.py`: the Rust port (`eri_pim_core::facts`) must give the same answers."""
    from brain_core import crm_facts as cf
    sens = cf.format_note("aaaaaaaaaaaa", "Told me the appointment moved", ["salute"], "chat-1:1", "2026-11-04")
    plain_fact = cf.format_note("bbbbbbbbbbbb", "Trip in May", [], "chat-1:1", "2026-11-03", manual=True)
    bodies = [
        "", "just a note", "  padded note  ", sens, plain_fact,
        "<p>" + sens.replace("\n", "</p><p>") + "</p>", sens.replace("\n", "<br>"), "<b>[eri-fact:cccccccccccc] #aa fonte=x data=2026-01-01</b>\ntext",
        "[eri-fact:zz] broken header\nbody", "[eri-fact:AAAAAAAAAAAA] upper hex\nbody", "[eri-fact:aaaaaaaaaaaaa] too long id\nbody",
        "[eri-fact:dddddddddddd] #abcdefghijklmnopqrstuvwxyz0123 #a #ok_tag-1 fonte=one fonte=two data=2026-02-02\nlong tags",
        "[eri-fact:eeeeeeeeeeee] #salute#legale #denaro fonte=x data=y manual\nmanual flag",
        "[eri-fact:ffffffffffff]\nno attributes", "[eri-fact:ffffffffffff] fonte=a\tdata=b\u00a0manual\nunicode blanks",
        "x" * 390 + " [eri-fact:aaaaaaaaaaaa] #sensibile fonte=a data=b\ntext", "y" * 410 + " [eri-fact:aaaaaaaaaaaa] #sensibile fonte=a data=b\ntext",
        "   [eri-fact:aaaaaaaaaaaa] #sensibile fonte=a data=b\n  indented text  ",
    ]
    out = []
    for b in bodies:
        out.append({"fn": "parse", "body": b, "out": cf.parse_note(b)})
        out.append({"fn": "is_sensitive", "body": b, "out": cf.is_sensitive(b)})
        out.append({"fn": "has_marker", "body": b, "out": cf.has_marker(b)})
    for fid, text, tags, source, date, manual in [("aaaaaaaaaaaa", " text ", [], "s", "d", False), ("aaaaaaaaaaaa", "t", ["salute"], "s", "d", False),
                                                  ("aaaaaaaaaaaa", "t", ["sensibile", "salute", "salute", ""], "s", "d", True), ("aaaaaaaaaaaa", "t", ["x1", "x1"], "a:b", "2026-01-01", True)]:
        out.append({"fn": "format", "args": [fid, text, tags, source, date, manual], "out": cf.format_note(fid, text, tags, source, date, manual)})
    for old in bodies:
        for text, tags in [("new text", None), (None, ["famiglia"]), ("new text", ["#Salute ", "x"]), (None, []), ("  ", None)]:
            out.append({"fn": "edit", "old": old, "text": text, "tags": tags, "out": cf.edit_note(old, text=text, tags=tags)})
    return {"version": 1, "cases": out}


def main():
    outs = {"expected.json": render(), "facts-vectors.json": render_facts()}
    if "--check" in sys.argv:
        for name, out in outs.items():
            path = os.path.join(HERE, name)
            if not os.path.exists(path) or open(path, encoding="utf-8").read() != out:
                print(f"pim-golden: {name} is stale: run `python3 shared/pim-golden/gen.py`")
                return 1
        print("pim-golden: up to date")
        return 0
    for name, out in outs.items():
        open(os.path.join(HERE, name), "w", encoding="utf-8").write(out)
    print(f"pim-golden: wrote {len(CASES['steps'])} steps")
    return 0


if __name__ == "__main__":
    sys.exit(main())
