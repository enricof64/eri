# SPDX-License-Identifier: MPL-2.0
"""Ingest suite: the People (eri-pim) source. Invented people, a fake Brain REST."""
from __future__ import annotations

import os
import types
import unittest
from unittest import mock

from test_support import ING, _IngestCase, _run

NOVA_NOTE_OK = "Nova prefers tea in the afternoon and moved to Luna Street in March."
SENSITIVE_NOTE = "[eri-fact:0123456789ab] #sensibile #salute fonte=chat data=2026-01-02\nNova has a private worry."


def person(pid, name, updated="2026-12-01T10:00:00Z", **extra):
    return {"id": pid, "complete_name": name, "updated_at": updated, **extra}


class _Resp:
    def __init__(self, status=200, body=None, headers=None):
        self.status_code = status
        self._body = body
        self.headers = headers or {}

    def json(self):
        return self._body


class _FakeBrain:
    """The Brain's `/v1/crm` and the person-card probe, per scope. `book[scope]` = {id: detail}."""

    def __init__(self, book, pim=True, list_status=200):
        self.book = book
        self.pim = pim
        self.list_status = list_status
        self.detail_status = {}
        self.requests = []

    def AsyncClient(self, *a, **k):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def get(self, path, params=None, headers=None):
        scope = (params or {}).get("user_id", "")
        self.requests.append((path, scope))
        if path.startswith("/v1/people/"):
            if not self.pim:
                return _Resp(503, {"detail": "needs pim"}, {"X-Error-Code": "people.pim_required"})
            return _Resp(404, {"detail": "not found"})
        if scope not in self.book:
            return _Resp(503, {"detail": f"CRM not configured for profile '{scope}'"})
        if path == "/v1/crm/contacts":
            if self.list_status != 200:
                return _Resp(self.list_status, {})
            rows = [{"id": i, "name": d["contact"]["complete_name"], "last_updated": d["contact"].get("updated_at")}
                    for i, d in self.book[scope].items()]
            return _Resp(200, {"contacts": rows, "total": len(rows)})
        pid = int(path.rsplit("/", 1)[1])
        if self.detail_status.get(pid, 200) != 200:
            return _Resp(self.detail_status[pid], {})
        return _Resp(200, self.book[scope][pid])


def detail(pid, name, notes=(), activities=(), reminders=(), phone="+33 6 12 34 56 78", email="nova@example.org", **ct):
    contact = person(pid, name, **ct)
    return {"contact": contact,
            "fields": [{"type": "phone", "label": "Phone", "value": phone}, {"type": "email", "label": "Email", "value": email}],
            "addresses": [], "activities": list(activities), "notes": list(notes), "notes_error": False,
            "reminders": list(reminders), "tags": []}


def note(nid, body):
    return {"id": nid, "body": body, "created_at": "2026-12-01T10:00:00Z", "updated_at": "2026-12-01T10:00:00Z"}


class TestPimSource(_IngestCase):
    def setUp(self):
        super().setUp()
        self.ingested, self.deleted, self.md_deleted = [], [], []
        self.known: dict = {}

        async def _ingest(text, source, title, doc_id="", file_type="text", content_hash="", user="", ocr_metadata=None,
                          doc_date="", meta=None, pages=None):
            self.ingested.append({"doc_id": doc_id, "user": user, "text": text, "title": title, "source": source,
                                  "hash": content_hash, "doc_date": doc_date})
            self.known.setdefault(doc_id, {})[user] = f"{content_hash}\0{ING.RAG_PIPELINE_VERSION}"
            return True

        async def _fetch_known(source, only_user=""):
            self.fetched_source = source
            return {d: {u: h for u, h in o.items() if not only_user or u == only_user}
                    for d, o in self.known.items() if any(not only_user or u == only_user for u in o)}

        async def _delete_known_owners(doc_id, source, known):
            for u in list((known.get(doc_id) or {})):
                self.deleted.append((doc_id, u))
                self.known.get(doc_id, {}).pop(u, None)
            return 1

        self.patch("rag_ingest", _ingest)
        self.patch("rag_fetch_known", _fetch_known)
        self.patch("rag_delete_known_owners", _delete_known_owners)
        self.patch("delete_markdown", lambda source, doc_id, user="": self.md_deleted.append((doc_id, user)))
        self.patch("all_users", lambda: ["alice", "chiara"])
        self.errors = self.collect_errors()

    def run_pass(self, brain, users=None):
        if users is not None:
            self.patch("all_users", lambda: users)
        self.patch("httpx", brain)
        _run(ING.ingest_pim())
        self.assertEqual(self.errors.messages, [])

    def doc(self, doc_id, user="alice"):
        for d in reversed(self.ingested):
            if d["doc_id"] == doc_id and d["user"] == user:
                return d

    # ── what a document holds ──────────────────────────────────────────────────
    def test_the_card_the_confirmed_notes_and_the_timeline_but_never_a_number_or_an_address(self):
        d = detail(3, "Nova Example", description="Neighbour and friend, runs a bakery.", nickname="Novi",
                   information={"career": {"job": "Baker", "company": "Example Bakery"},
                                "dates": {"birthdate": {"date": "1990-04-02T00:00:00Z", "is_year_unknown": False}},
                                "relationships": {"sibling": {"contacts": [{"relationship": {"name": "sibling"}, "contact": {"complete_name": "Luna Example"}}]}}},
                   notes=[note(1, NOVA_NOTE_OK), note(2, SENSITIVE_NOTE)],
                   activities=[{"id": 9, "summary": "x3 (in 2 out 1)", "description": "SECRET BODY", "happened_at": "2026-12-20"},
                               {"id": 8, "summary": "Called about the fair", "description": None, "happened_at": "2026-11-02"}],
                   reminders=[{"title": "Bring the jam", "next_expected_date": "2027-01-05"}])
        self.run_pass(_FakeBrain({"alice": {3: d}}), users=["alice"])
        text = self.doc("pim:3")["text"]
        self.assertEqual(self.doc("pim:3")["source"], "pim")
        for want in ("# Nova Example", "Nickname: Novi", "Work: Baker, Example Bakery", "Neighbour and friend", "Birthday: 1990-04-02",
                     "Relationships: sibling: Luna Example", "Note: " + NOVA_NOTE_OK, "Timeline: 2026-12-20 x3 (in 2 out 1)",
                     "Timeline: 2026-11-02 Called about the fair", "Reminder: Bring the jam (2027-01-05)"):
            self.assertIn(want, text)
        for never in ("+33", "nova@example.org", "SECRET BODY", "private worry", "eri-fact", "#sensibile"):
            self.assertNotIn(never, text)
        self.assertEqual(text.index("2026-12-20") < text.index("2026-11-02"), True, "newest first")

    def test_a_card_with_only_a_name_is_not_indexed(self):
        self.run_pass(_FakeBrain({"alice": {4: detail(4, "Bo")}}), users=["alice"])
        self.assertEqual(self.ingested, [])

    def test_the_timeline_is_capped_to_the_newest_30(self):
        acts = [{"summary": f"entry {i:02d}", "happened_at": f"2026-01-{i:02d}"} for i in range(1, 29)] + \
               [{"summary": f"later {i}", "happened_at": f"2026-02-{i:02d}"} for i in range(1, 6)]
        self.run_pass(_FakeBrain({"alice": {5: detail(5, "Luna Example", description="Colleague at the fair committee.", activities=acts)}}), users=["alice"])
        text = self.doc("pim:5")["text"]
        self.assertEqual(text.count("Timeline:"), 30)
        self.assertIn("later 5", text)
        self.assertNotIn("entry 01", text)

    # ── scopes ────────────────────────────────────────────────────────────────
    def test_each_scope_reads_its_own_book_and_a_scope_without_a_service_is_skipped(self):
        brain = _FakeBrain({"alice": {1: detail(1, "Nova Example", description="Alice's neighbour, a baker.")},
                            "chiara": {2: detail(2, "Luna Example", description="Chiara's colleague from the choir.")}})
        self.run_pass(brain, users=["alice", "chiara", "dave"])
        self.assertEqual([(d["doc_id"], d["user"]) for d in self.ingested], [("pim:1", "alice"), ("pim:2", "chiara")])
        self.assertIn(("/v1/crm/contacts", "dave"), brain.requests)
        self.assertFalse([r for r in brain.requests if r[1] == "alice" and r[0].endswith("/2")])

    def test_a_brain_that_still_serves_the_external_crm_is_never_read(self):
        brain = _FakeBrain({"alice": {1: detail(1, "Nova Example", description="Should never be indexed as pim.")}}, pim=False)
        self.known["pim:1"] = {"alice": "old"}
        self.run_pass(brain, users=["alice"])
        self.assertEqual(self.ingested, [])
        self.assertEqual(self.deleted, [])
        self.assertFalse([r for r in brain.requests if r[0].startswith("/v1/crm")])

    # ── incremental ───────────────────────────────────────────────────────────
    def test_a_second_pass_embeds_nothing_and_a_new_note_embeds_only_that_person(self):
        book = {"alice": {1: detail(1, "Nova Example", description="Baker next door, knows everyone on the street.", notes=[note(1, NOVA_NOTE_OK)]),
                          2: detail(2, "Luna Example", description="Choir friend from the old town.")}}
        brain = _FakeBrain(book)
        self.run_pass(brain, users=["alice"])
        self.assertEqual(len(self.ingested), 2)
        self.run_pass(brain)
        self.assertEqual(len(self.ingested), 2)
        # the person row does not move when a note is added: the content hash is the cursor
        book["alice"][1]["notes"].append(note(2, "Nova won the jam prize at the fair."))
        self.run_pass(brain)
        self.assertEqual([d["doc_id"] for d in self.ingested[2:]], ["pim:1"])
        self.assertIn("jam prize", self.ingested[-1]["text"])

    def test_a_confirmed_note_enters_and_a_note_made_private_leaves(self):
        book = {"alice": {1: detail(1, "Nova Example", description="Baker next door, knows everyone on the street.", notes=[])}}
        brain = _FakeBrain(book)
        self.run_pass(brain, users=["alice"])
        self.assertNotIn("Note:", self.ingested[-1]["text"])
        book["alice"][1]["notes"] = [note(1, NOVA_NOTE_OK)]          # the person confirmed it
        self.run_pass(brain)
        self.assertIn("Note: " + NOVA_NOTE_OK, self.ingested[-1]["text"])
        book["alice"][1]["notes"] = []                              # kept private afterwards
        self.run_pass(brain)
        self.assertNotIn("Note:", self.ingested[-1]["text"])

    # ── removed people ────────────────────────────────────────────────────────
    def test_a_removed_person_is_deleted_from_the_index_and_the_mirror(self):
        book = {"alice": {1: detail(1, "Nova Example", description="Baker next door, knows everyone on the street."), 2: detail(2, "Luna Example", description="Choir friend from the old town.")}}
        brain = _FakeBrain(book)
        self.run_pass(brain, users=["alice"])
        del book["alice"][2]
        self.run_pass(brain)
        self.assertEqual(self.deleted, [("pim:2", "alice")])
        self.assertEqual(self.md_deleted, [("pim:2", "alice")])

    def test_an_incomplete_pass_deletes_nothing(self):
        book = {"alice": {1: detail(1, "Nova Example", description="Baker next door, knows everyone on the street."), 2: detail(2, "Luna Example", description="Choir friend from the old town.")}}
        brain = _FakeBrain(book)
        self.run_pass(brain, users=["alice"])
        # one detail fails, and the other person is gone: the pass is incomplete, so nothing is deleted
        brain.detail_status[1] = 500
        del book["alice"][2]
        self.run_pass(brain)
        self.assertEqual(self.deleted, [])
        self.assertEqual(self.md_deleted, [])

    def test_notes_that_could_not_be_read_keep_the_document_as_it_is(self):
        book = {"alice": {1: detail(1, "Nova Example", description="Baker next door, knows everyone on the street.", notes=[note(1, NOVA_NOTE_OK)])}}
        brain = _FakeBrain(book)
        self.run_pass(brain, users=["alice"])
        book["alice"][1]["notes"] = []
        book["alice"][1]["notes_error"] = True
        self.run_pass(brain)
        self.assertEqual(len(self.ingested), 1, "a thinner document does not replace the good one")
        self.assertEqual(self.deleted, [])

    def test_a_failed_list_is_a_recorded_failure_and_deletes_nothing(self):
        brain = _FakeBrain({"alice": {1: detail(1, "Nova Example", description="Baker next door, knows everyone on the street.")}})
        self.run_pass(brain, users=["alice"])
        brain.list_status = 500
        errors = self.collect_errors()
        self.patch("httpx", brain)
        _run(ING.ingest_pim())
        self.assertTrue(any("contact list HTTP 500" in m for m in errors.messages))
        self.assertEqual(self.deleted, [])


class TestPimSwitch(_IngestCase):
    """The source is off unless INGEST_PIM says on; off, the cycle runs nothing and publishes `retired`."""

    def test_default_off_and_on_with_the_flag(self):
        from ingest_core import switch
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("INGEST_PIM", None)
            os.environ.pop("INGEST_SOURCES_OFF", None)
            self.assertTrue(switch.is_off("pim"))
        for v in ("on", "1", "true", "YES"):
            with mock.patch.dict(os.environ, {"INGEST_PIM": v}):
                os.environ.pop("INGEST_SOURCES_OFF", None)
                self.assertFalse(switch.is_off("pim"), v)
        with mock.patch.dict(os.environ, {"INGEST_PIM": "on", "INGEST_SOURCES_OFF": "pim"}):
            self.assertTrue(switch.is_off("pim"), "the explicit off list still wins")
        with mock.patch.dict(os.environ, {"INGEST_PIM": "off", "INGEST_SOURCES_OFF": "monica"}):
            self.assertFalse(switch.is_off("immich"))

    def test_the_cycle_runs_it_after_monica_and_never_runs_the_body_when_off(self):
        from ingest_core import cycle
        names = [n for n, _ in cycle._jobs()]
        self.assertEqual(names.index("pim"), names.index("monica") + 1)
        ran = []
        posts = []

        async def _post(path, **kw):
            posts.append((path, kw.get("params")))
            return types.SimpleNamespace(json=lambda: {})

        self.patch("_rag_post", _post)
        self.patch("ingest_pim", self._stub(ran))
        with mock.patch.dict(os.environ, {}):
            os.environ.pop("INGEST_PIM", None)
            os.environ.pop("INGEST_SOURCES_OFF", None)
            _run(ING._run_source("pim", cycle._resolve("pim", "ingest_core.sources.-:ingest_pim")))
        self.assertEqual(ran, [])
        self.assertIn(("/v1/ingest-status/pim", {"status": "retired"}), posts)

    @staticmethod
    def _stub(ran):
        async def _s(*a, **k):
            ran.append(1)
        return _s


if __name__ == "__main__":
    unittest.main()
