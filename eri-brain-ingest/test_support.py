# SPDX-License-Identifier: MPL-2.0
"""Shared helpers for the ingest test suites: the loader that imports `ingest.py` offline, fake HTTP servers and base test case."""
from __future__ import annotations

import asyncio
import importlib.util
import json
import logging
import os
import re
import sys
import types
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

_HERE = Path(__file__).resolve().parent
_ROOT = _HERE.parent
# `ingest.py` does `sys.path.insert(0, "/app/packages")` and then imports brain_core:
# that path exists in the container, not here. Point at the versioned tree
# instead, so the connector catalogue under test is the real one.
if str(_ROOT / "packages") not in sys.path:
    sys.path.insert(0, str(_ROOT / "packages"))

INGEST_PY = _HERE / "ingest.py"


# ── Loader: ingest.py imported by path, without network ────────────────

class _StubScheduler:
    """No test needs APScheduler: cycles are invoked by hand here."""

    def __init__(self, *a, **k):
        self.jobs = []

    def add_job(self, func, *a, **k):
        self.jobs.append((func, a, k))

    def start(self):
        pass


def _ensure_apscheduler():
    try:
        import apscheduler.schedulers.asyncio  # noqa: F401
        return
    except ImportError:
        pass
    root = types.ModuleType("apscheduler")
    schedulers = types.ModuleType("apscheduler.schedulers")
    aio = types.ModuleType("apscheduler.schedulers.asyncio")
    aio.AsyncIOScheduler = _StubScheduler
    schedulers.asyncio = aio
    root.schedulers = schedulers
    sys.modules.update({"apscheduler": root,
                        "apscheduler.schedulers": schedulers,
                        "apscheduler.schedulers.asyncio": aio})


class _NoNetwork:
    """Takes the place of the `httpx` module inside the loaded module.

    Any access to an attribute needed to make a request raises. Tests that
    want to simulate a server replace `mod.httpx` with an explicit double;
    all the others get the guarantee that the code under test never left the
    machine.
    """

    _PASSTHROUGH = ("Response", "HTTPError", "HTTPStatusError", "RequestError",
                    "TimeoutException", "ConnectError")

    def __init__(self, real):
        self._real = real

    def __getattr__(self, name):
        if name in self._PASSTHROUGH:
            return getattr(self._real, name)
        raise AssertionError(
            f"test offline: ingest.py ha tentato una chiamata di rete (httpx.{name})")


class _NoSleep:
    """`asyncio` with `sleep` defused: the `rag_ingest` backoff is 40 seconds
    over three attempts, and the test must verify the timings, not endure them."""

    def __init__(self, real, recorder):
        self._real = real
        self._recorder = recorder

    def __getattr__(self, name):
        return getattr(self._real, name)

    async def sleep(self, delay, *a, **k):
        self._recorder.append(delay)


class _ErrorCollector(logging.Handler):
    """Several ingestors swallow their own exceptions: without collecting the
    ERRORs, a real failure would pass for «no documents to process»."""

    def __init__(self):
        super().__init__(level=logging.ERROR)
        self.messages: list[str] = []

    def emit(self, record):
        self.messages.append(record.getMessage())


_LOAD_COUNTER = [0]


# Base environment: turns off auto-tagging (an LLM call per document) and the
# Healthchecks ping, and pins the values the tests take for granted.
_BASE_ENV = {
    "AUTOTAG_ENABLED": "0",
    # extraction in-process: the suite patches `extract_text`, which a child process would not see
    # (test_extract_child.py runs the real child)
    "INGEST_EXTRACT_ISOLATION": "inline",
    "DAV_DISCOVERY": "off", "OUTBOUND_GUARD_MODE": "off",   # no network in tests
    "HC_PING_URL": "",
    # no default OCR/STT service any more: the tests that exercise them get a (faked) one
    "OCR_PROXY_URL": "http://ocr.test", "SPEACHES_URL": "http://stt.test",
    "BRAIN_REST_TOKEN": "",
    "INGEST_USER": "alice",
    # The code's default no longer names anyone: the tests' rules do.
    "NC_USER_RULES": "bob=Bob;family=Family,Famiglia,Shared",
    "PAPERLESS_TAG_USERS": "bob=bob;family=family,famiglia",
    "RAG_PIPELINE_VERSION": "v1",
    "INCREMENTAL_SYNC_DAYS": "7",
    "FULL_RESCAN_DAYS": "7",
}


def service_source() -> str:
    """The text of every source file of the service: `ingest.py` and `ingest_core/`."""
    files = [INGEST_PY, *sorted((_HERE / "ingest_core").rglob("*.py"))]
    return "\n".join(f.read_text(encoding="utf-8") for f in files)


class _SharedNamespace(types.ModuleType):
    """`ingest.py` plus the `ingest_core` modules, seen as ONE namespace.

    The service code is split across modules, and each module binds the names
    it imports (`from ingest_core.rag import rag_ingest`). A test that patches
    `mod.rag_ingest` or `mod.MARKDOWN_DIR` must reach every one of those
    bindings, exactly as it did when everything lived in a single file: so
    reading falls back to the submodules and writing updates every module that
    holds the name.
    """

    def __getattr__(self, name):
        for part in self.__dict__["_parts"]:
            if name in part.__dict__:
                return part.__dict__[name]
        raise AttributeError(name)

    def __setattr__(self, name, value):
        held = False
        for part in self.__dict__["_parts"]:
            if name in part.__dict__:
                part.__dict__[name] = value
                held = True
        if name in self.__dict__ or not held:
            super().__setattr__(name, value)


def load_ingest(**env) -> types.ModuleType:
    """A fresh copy of ingest.py (and of every ingest_core module) with the given environment.

    One copy per call because several constants (NC_RULES, PAPERLESS_RULES,
    AFFINE_OWNERS, MARKDOWN_DIR, STATE_FILE...) are computed **at import**:
    changing the environment variable afterwards does not touch them, which is
    exactly the kind of detail a test must pin down instead of working around.
    """
    _ensure_apscheduler()
    if str(_HERE) not in sys.path:
        sys.path.insert(0, str(_HERE))
    for key in [k for k in sys.modules if k == "ingest_core" or k.startswith("ingest_core.")]:
        del sys.modules[key]
    _LOAD_COUNTER[0] += 1
    name = f"_ingest_under_test_{_LOAD_COUNTER[0]}"
    merged = {**_BASE_ENV, **env}
    saved = {k: os.environ.get(k) for k in merged}
    os.environ.update({k: str(v) for k, v in merged.items()})
    try:
        spec = importlib.util.spec_from_file_location(name, INGEST_PY)
        mod = importlib.util.module_from_spec(spec)
        sys.modules[name] = mod
        spec.loader.exec_module(mod)
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    mod.__dict__["_parts"] = tuple(m for k, m in sorted(sys.modules.items())
                                   if k.startswith("ingest_core.") and m is not None)
    mod.__class__ = _SharedNamespace
    mod.httpx = _NoNetwork(mod.httpx)
    # `httpx` lives in the ingest_core modules, not in this one's own __dict__. pytest >= 9.2 restores a
    # monkeypatched attribute from the INSTANCE __dict__ (it used to ask getattr), found nothing, and
    # tore the patch down with delattr -> AttributeError at teardown. Keep a copy in the instance
    # (`__setattr__` above updates both places from now on).
    mod.__dict__["httpx"] = mod.httpx
    return mod


def _repoint(mod, directory: str):
    """Move state and mirror into a temporary directory.

    STATE_FILE and HEARTBEAT_FILE are derived from MARKDOWN_DIR at import time,
    so all three must be reassigned: it is the same derivation that
    `TestHeartbeat` verifies.
    """
    mod.MARKDOWN_DIR = directory
    mod.STATE_FILE = os.path.join(directory, ".ingest-state.json")
    mod.HEARTBEAT_FILE = os.path.join(directory, ".ingest-heartbeat")


def _run(coro):
    return asyncio.run(coro)


def _async_stub(result=None, calls=None, raises=None):
    async def _stub(*a, **k):
        if calls is not None:
            calls.append((a, k))
        if raises is not None:
            raise raises
        return result
    return _stub


def _has_nul(value) -> bool:
    if isinstance(value, str):
        return "\x00" in value
    if isinstance(value, dict):
        return any(_has_nul(k) or _has_nul(v) for k, v in value.items())
    if isinstance(value, (list, tuple)):
        return any(_has_nul(v) for v in value)
    return False


class _IngestCase(unittest.TestCase):
    """Own state and mirror, and every patch on the module is removed at the end."""

    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.dir = self._tmp.name
        _repoint(ING, self.dir)
        ING._enqueue_failures.clear()
        ING._degraded_sources.clear()
        self.addCleanup(self._tmp.cleanup)

    def patch(self, name, value):
        old = getattr(ING, name)
        setattr(ING, name, value)
        self.addCleanup(setattr, ING, name, old)
        return value

    def collect_errors(self) -> _ErrorCollector:
        handler = _ErrorCollector()
        ING.log.addHandler(handler)
        self.addCleanup(ING.log.removeHandler, handler)
        return handler


# ── 6. A full Nextcloud cycle, without network ─────────────────────────────

class _FakeResponse:
    def __init__(self, text="", status_code=207):
        self.text = text
        self.status_code = status_code

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class _FakeWebDAV:
    """A fake WebDAV server that answers PROPFIND with the given tree.

    The tree is {href: etag}; directories are the hrefs ending with '/'.
    It exercises the Depth 1 walk, etag extraction and reconciliation for
    real, which is where the deletion decisions live.
    """

    def __init__(self, tree: dict):
        self.tree = tree
        self.propfinds: list[str] = []

    def AsyncClient(self, *a, **k):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def request(self, method, url, headers=None, content=None):
        assert method == "PROPFIND", method
        self.propfinds.append(url)
        current = "/" + url.split("/", 3)[3]
        blocks = []
        for href, etag in self.tree.items():
            parent = href.rstrip("/").rsplit("/", 1)[0] + "/"
            if href != current and parent != current:
                continue
            body = ("<d:resourcetype><d:collection/></d:resourcetype>" if href.endswith("/") else
                    "<d:resourcetype/><d:getlastmodified>Mon, 26 Jul 2026 20:12:16 GMT</d:getlastmodified>")
            blocks.append(f"<d:response><d:href>{href}</d:href><d:propstat><d:prop>"
                          f"<d:getetag>&quot;{etag}&quot;</d:getetag>{body}</d:prop>"
                          f"<d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>")
        return _FakeResponse("<d:multistatus xmlns:d=\"DAV:\" xmlns:nc=\"http://nextcloud.org/ns\">" + "".join(blocks) + "</d:multistatus>")


# ── 6b. Paperless: `doc_date` = created, `meta` = names (not ids) ────────────

class _FakePaperlessAPI:
    """The Paperless API proper: users, tags, correspondent/document_type and the
    documents page. The SHAPE is the real one (numeric ids resolved to names
    through separate tables); the CONTENT (names, dates) is made up."""

    def __init__(self, docs):
        self.docs = docs

    def AsyncClient(self, *a, **k):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def get(self, url, params=None, headers=None):
        if url.startswith("/api/tags/"):
            return _FakeResponse(json.dumps({"results": []}), 200)
        if url.startswith("/api/correspondents/"):
            return _FakeResponse(json.dumps(
                {"results": [{"id": 1, "name": "acme"}], "next": None}), 200)
        if url.startswith("/api/document_types/"):
            return _FakeResponse(json.dumps(
                {"results": [{"id": 1, "name": "invoice"}], "next": None}), 200)
        if url.startswith("/api/users/"):
            return _FakeResponse(json.dumps(
                {"results": [{"id": 10, "username": "alice"}], "next": None}), 200)
        if url.startswith("/api/ui_settings/"):
            return _FakeResponse(json.dumps({"user": {"username": "alice"}}), 200)
        if url.startswith("/api/documents/"):
            return _FakeResponse(json.dumps({"results": self.docs, "next": None}), 200)
        raise AssertionError(f"percorso non previsto: {url}")


# ── 7. Calendar: recurrences must be expanded, and only once ───────────────
#
# The failure these tests pin down: without `<C:expand>` the CalDAV REPORT returns
# the MASTER event, and its DTSTART is the FIRST occurrence of the series. For an
# annual recurring event that is the first year of the series: the first
# occurrence's date ended up in the RAG as the event date, and the Brain answered
# with that old year instead of the next occurrence.
#
# The second half of the problem is identity: the UID is the SAME for all the
# occurrences of a series. Expanding without changing the doc_id rule means N
# occurrences overwriting each other on a single document, rewritten (and
# re-embedded) on every cycle.

class _FakeCalDAV:
    """Fake CalDAV server that *decides* whether to expand, as SabreDAV does.

    Expansion only happens if the request contains `<c:expand`: that is how
    the test verifies the ingest really asks for it, instead of merely
    checking the result of an accommodating double.
    """

    HOME = "/remote.php/dav/calendars/admin/"
    CAL = "/remote.php/dav/calendars/admin/personal/"

    def __init__(self, events, ctag="ctag-1", home=None, cal=None):
        self.events = events          # list of dicts with UID/SUMMARY/DTSTART/RRULE
        self.ctag = ctag
        self.expand_requested = []
        # Instance over class: the per-user tests need two servers with
        # different paths — and, for the worst case of the watermark, two
        # servers with *identical* paths.
        if home: self.HOME = home
        if cal: self.CAL = cal
        self.reports = []             # hrefs a REPORT was made on

    def AsyncClient(self, *a, **k):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    # -- minimal expansion: FREQ=YEARLY and FREQ=WEEKLY, which are the two real cases
    @staticmethod
    def _occurrences(ev, start, end):
        from datetime import date, timedelta
        d0 = date(int(start[0:4]), int(start[4:6]), int(start[6:8]))
        d1 = date(int(end[0:4]), int(end[4:6]), int(end[6:8]))
        raw = ev["DTSTART"]
        d = date(int(raw[0:4]), int(raw[4:6]), int(raw[6:8]))
        rule = ev.get("RRULE", "")
        if not rule:
            return [d] if d0 <= d <= d1 else []
        out = []
        if "YEARLY" in rule:
            for year in range(d0.year, d1.year + 1):
                try:
                    cand = d.replace(year=year)
                except ValueError:          # 29 February in a non-leap year
                    continue
                if d0 <= cand <= d1:
                    out.append(cand)
        elif "WEEKLY" in rule:
            cand = d
            while cand < d0:
                cand += timedelta(days=7)
            while cand <= d1:
                out.append(cand)
                cand += timedelta(days=7)
        return out

    def _vevent(self, ev, day=None):
        stamp = day.strftime("%Y%m%d") if day else ev["DTSTART"]
        value = ";VALUE=DATE" if ev.get("all_day", True) else ""
        lines = ["BEGIN:VEVENT", f"UID:{ev['UID']}", f"SUMMARY:{ev['SUMMARY']}",
                 f"DTSTART{value}:{stamp}"]
        if ev.get("LOCATION"):
            lines.append(f"LOCATION:{ev['LOCATION']}")
        if day is not None and ev.get("RRULE"):
            lines.append(f"RECURRENCE-ID{value}:{stamp}")
        elif ev.get("RRULE"):
            lines.append(f"RRULE:{ev['RRULE']}")
        lines.append("END:VEVENT")
        return "\n".join(lines)

    async def request(self, method, url, headers=None, content=None):
        if method == "PROPFIND":
            body = (f"<d:response><d:href>{self.HOME}</d:href>"
                    "<d:resourcetype><d:collection/></d:resourcetype></d:response>"
                    f"<d:response><d:href>{self.CAL}</d:href>"
                    f"<cs:getctag>{self.ctag}</cs:getctag></d:response>")
            return _FakeResponse("<d:multistatus>" + body + "</d:multistatus>")
        assert method == "REPORT", method
        self.reports.append(url)
        expand = "<c:expand" in content
        self.expand_requested.append(expand)
        rng = re.search(r'<c:expand start="(\d{8})T[^"]*" end="(\d{8})T', content or "")
        blocks = []
        for ev in self.events:
            if expand and rng:
                for day in self._occurrences(ev, rng.group(1), rng.group(2)):
                    blocks.append(self._vevent(ev, day if ev.get("RRULE") else None))
            else:
                blocks.append(self._vevent(ev))
        data = "".join(f"<c:calendar-data>BEGIN:VCALENDAR\n{b}\nEND:VCALENDAR</c:calendar-data>"
                       for b in blocks)
        return _FakeResponse("<d:multistatus>" + data + "</d:multistatus>")


CAL_ING = load_ingest(NEXTCLOUD_URL="http://nc.example", NEXTCLOUD_USER="admin",
                      NEXTCLOUD_PASSWORD="segreto", CALDAV_OWNER="family")


# ── The calendar becomes per-user ──────────────────────────────────────────
# The `caldav` connector was declared `per_user` in the catalogue but
# implemented as single-account: global Nextcloud credentials and all events
# attributed to CALDAV_OWNER. The cases below pin the four invariants that
# silently break when a connector goes per-user — none of the four raises an
# exception, three of the four delete or lose data.

class _CalDAVFarm:
    """Several fake CalDAV servers behind a single `httpx` double, told apart by
    AUTHENTICATION.

    That is the point of the test: if the ingest kept going out with the
    global Nextcloud credentials, the lookup would fail and the test would say
    *which* credentials it saw, instead of passing on an accommodating double."""

    def __init__(self, by_auth: dict):
        self.by_auth = {tuple(k): v for k, v in by_auth.items()}
        self.seen_auth: list = []

    def AsyncClient(self, *a, auth=None, **k):
        self.seen_auth.append(tuple(auth or ()))
        srv = self.by_auth.get(tuple(auth or ()))
        if srv is None:
            raise AssertionError(f"credenziali non previste dal test: {auth!r} "
                                 f"(note: {sorted(self.by_auth)})")
        return srv


# Module with a synthetic regression configuration: global Nextcloud
# configured, CALDAV_OWNER=family, no CALDAV_DAYS_* variables.
CALU_ING = load_ingest(NEXTCLOUD_URL="http://nc.example", NEXTCLOUD_USER="admin",
                       NEXTCLOUD_PASSWORD="segreto", CALDAV_OWNER="family",
                       INGEST_USER="alice")


class _WarningCollector(logging.Handler):
    def __init__(self):
        super().__init__(level=logging.WARNING)
        self.messages: list[str] = []

    def emit(self, record):
        self.messages.append(record.getMessage())


# ── 12. Monica: the activities, which never made it into the RAG ─────────────────────

class _FakeMonica:
    """The Monica API, with only the two collections the connector reads.

    The SHAPE is the real one of `GET /api/activities`, emoji included: it is
    the response that motivated this work, and making up another would mean
    testing an imaginary contract. The CONTENT is made up: names, descriptions,
    places, dates, quantities and identifiers.
    """

    CONTATTI = [
        {"id": 2, "complete_name": "Bob Esempio (Bob)",
         "updated_at": "2026-03-21T10:00:00Z",
         "description": "Amica di famiglia, vive in citta', lavora in un negozio.",
         "information": {"dates": {"birthdate": {"date": "1990-01-01T00:00:00Z"}}}},
        {"id": 280, "complete_name": "Mario Rossi",
         "updated_at": "2026-03-21T11:00:00Z",
         "description": "Titolare dell'account, gestisce il server di casa.",
         "information": {}},
    ]

    ATTIVITA = [
        {"id": 2, "summary": "📸 2 foto insieme", "description": None,
         "happened_at": "2026-03-02", "activity_type": None,
         "updated_at": "2026-03-21T09:00:00Z",
         "attendees": {"total": 1, "contacts": [
             {"id": 2, "complete_name": "Bob Esempio (Bob)"}]}},
        {"id": 6, "summary": "📸 46 foto insieme a Exempleville", "description": None,
         "happened_at": "2026-03-09", "activity_type": None,
         "updated_at": "2026-03-21T09:00:00Z",
         "attendees": {"total": 1, "contacts": [
             {"id": 2, "complete_name": "Bob Esempio (Bob)"}]}},
        # The activity that proves the point: `updated_at` 2026-04-27, against
        # contact 280's `updated_at`, which is stuck at 2026-03-21T11:00:00Z.
        {"id": 8, "summary": "📸 2 foto insieme", "description": None,
         "happened_at": "2026-04-20", "activity_type": None,
         "updated_at": "2026-04-27T04:00:00Z",
         "attendees": {"total": 1, "contacts": [
             {"id": 280, "complete_name": "Mario Rossi"}]}},
    ]

    def __init__(self, contatti=None, attivita=None, stato_attivita=200, note=None):
        self.note = note or []
        self.contatti = self.CONTATTI if contatti is None else contatti
        self.attivita = self.ATTIVITA if attivita is None else attivita
        self.stato_attivita = stato_attivita
        self.richieste: list[str] = []

    # -- disguise as an httpx module ---------------------------------------
    def AsyncClient(self, *a, **k):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def get(self, path, headers=None):
        self.richieste.append(path)
        if path.startswith("/api/activities"):
            if self.stato_attivita != 200:
                return _FakeResponse("", self.stato_attivita)
            return _FakeResponse(json.dumps({"data": self.attivita, "links": {}}), 200)
        if path.startswith("/api/contacts/") and "/notes" in path:
            return _FakeResponse(json.dumps({"data": self.note}), 200)
        if path.startswith("/api/contacts/") and "/reminders" in path:
            return _FakeResponse(json.dumps({"data": []}), 200)
        if path.startswith("/api/contacts"):
            return _FakeResponse(json.dumps({"data": self.contatti, "links": {}}), 200)
        raise AssertionError(f"percorso non previsto: {path}")


def _json_response(self):
    return json.loads(self.text)


_FakeResponse.json = _json_response


# ── 8b. Per-day sources: doc_date = the document's day ────────────

def _dumps(obj):
    return json.dumps(obj)


class _FakeDawarichAPI:
    def __init__(self, visits):
        self.visits = visits

    def AsyncClient(self, *a, **k):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def get(self, url, *a, **k):
        if url.startswith("/api/v1/areas"):
            return _FakeResponse(json.dumps([]), 200)
        if url.startswith("/api/v1/visits"):
            return _FakeResponse(json.dumps(self.visits), 200)
        raise AssertionError(url)


class _FakeImmichAPI:
    def __init__(self, items):
        self.items = items

    def AsyncClient(self, *a, **k):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def post(self, url, json=None, headers=None):
        return _FakeResponse(_dumps({"assets": {"items": self.items}}), 200)


class _FakeWearablesAPI:
    def __init__(self, sleep_rows):
        self.sleep_rows = sleep_rows

    def AsyncClient(self, *a, **k):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def get(self, url, params=None, headers=None):
        if url.endswith("/sleep"):
            return _FakeResponse(_dumps({"data": self.sleep_rows}), 200)
        if url.endswith("/recovery"):
            return _FakeResponse(_dumps({"data": []}), 200)
        raise AssertionError(url)


# One shared instance: `_IngestCase` patches it and the suites read it.
ING = load_ingest()
