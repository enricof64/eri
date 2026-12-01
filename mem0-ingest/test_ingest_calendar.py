# SPDX-License-Identifier: AGPL-3.0-only
"""Ingest suite: _FakeCalDAV TestCalendarioRicorrenze _CalDAVFarm TestCalendarioPerUtente CAL_ING CALU_ING"""
from __future__ import annotations

import re
import unittest
from datetime import datetime
from tempfile import TemporaryDirectory

from test_support import (
    CAL_ING,
    CALU_ING,
    _CalDAVFarm,
    _ErrorCollector,
    _FakeCalDAV,
    _repoint,
    _run,
    _WarningCollector,
)


class TestCalendarioRicorrenze(unittest.TestCase):

    COMPLEANNO = {"UID": "bday-luca", "SUMMARY": "🎂 Luca Bianchi (1990)",
                  "DTSTART": "19900905", "RRULE": "FREQ=YEARLY",
                  "LOCATION": "casa dei Bianchi"}
    SETTIMANALE = {"UID": "yoga", "SUMMARY": "Corso di yoga del martedì",
                   "DTSTART": "20260106", "RRULE": "FREQ=WEEKLY",
                   "LOCATION": "palestra di quartiere"}
    SINGOLO = {"UID": "notaio", "SUMMARY": "Appuntamento dal notaio per il rogito",
               "DTSTART": "", "LOCATION": "studio notarile"}

    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.dir = self._tmp.name
        _repoint(CAL_ING, self.dir)
        self.addCleanup(self._tmp.cleanup)
        self.ingested: list = []
        self.deleted: list = []
        self.known: dict = {}

        async def _ingest(text, source, title, doc_id="", file_type="text",
                          content_hash="", user="", ocr_metadata=None,
                          doc_date="", meta=None, pages=None):
            self.ingested.append({"doc_id": doc_id, "text": text, "user": user,
                                  "doc_date": doc_date})
            self.known.setdefault(doc_id, {})[user] = f"{content_hash}\0v1"
            return True

        async def _fetch_known(source, only_user=""):
            return {k: dict(v) for k, v in self.known.items()}

        async def _delete_known_owners(doc_id, source, known):
            self.deleted.append(doc_id)
            self.known.pop(doc_id, None)
            return 1

        self.patch("rag_ingest", _ingest)
        self.patch("rag_fetch_known", _fetch_known)
        self.patch("rag_delete_known_owners", _delete_known_owners)
        self.warnings = _WarningCollector()
        CAL_ING.log.addHandler(self.warnings)
        self.addCleanup(CAL_ING.log.removeHandler, self.warnings)

    def patch(self, name, value):
        old = getattr(CAL_ING, name)
        setattr(CAL_ING, name, value)
        self.addCleanup(setattr, CAL_ING, name, old)
        return value

    def _cycle(self, server):
        self.patch("httpx", server)
        _run(CAL_ING.ingest_calendar())
        return {d["doc_id"]: d["text"] for d in self.ingested}

    @staticmethod
    def _date_of(text: str) -> str:
        m = re.search(r"^Date: (\S+)$", text, re.M)
        return m.group(1) if m else ""

    # -- 1. yearly recurrence: the birthday, not the birth year --------------

    def test_ricorrenza_annuale_indicizzata_alla_prossima_occorrenza(self):
        srv = _FakeCalDAV([self.COMPLEANNO])
        docs = self._cycle(srv)
        self.assertTrue(all(srv.expand_requested),
                        "il REPORT deve chiedere <C:expand>: senza, il server "
                        "torna il master e il DTSTART e' la prima occorrenza")
        anni = sorted(self._date_of(t)[:4] for t in docs.values())
        oggi = datetime.now().year
        self.assertTrue(anni, "nessun documento generato per la ricorrenza")
        self.assertNotIn("1990", anni,
                         "l'anno di nascita non e' una data del calendario")
        for a in anni:
            self.assertIn(int(a), (oggi, oggi + 1))

    def test_ricorrenza_annuale_almeno_una_occorrenza_futura(self):
        """The forward window must guarantee that every FREQ=YEARLY has an
        indexed occurrence *whatever* the day of the year: it is the difference
        between answering and not answering the question "when is X's
        birthday". With the previous 90 days, 3/4 of the year was missing."""
        from datetime import date, timedelta
        oggi = date.today()
        for offset in (5, 100, 200, 300):
            giorno = oggi + timedelta(days=offset)
            ev = dict(self.COMPLEANNO, UID=f"bday-{offset}",
                      DTSTART=f"1980{giorno.month:02d}{giorno.day:02d}")
            self.ingested.clear()
            self.known.clear()
            # Different CTag on every pass: the state is shared within the test and
            # with the same CTag the second pass would skip the REPORT.
            docs = self._cycle(_FakeCalDAV([ev], ctag=f"ctag-{offset}"))
            future = [d for d in (self._date_of(t) for t in docs.values())
                      if d >= oggi.isoformat()]
            self.assertTrue(future,
                            f"compleanno fra {offset} giorni: nessuna occorrenza "
                            f"futura indicizzata (finestra troppo corta)")

    # -- 2. weekly recurrence -----------------------------------------------

    def test_ricorrenza_settimanale_un_documento_per_occorrenza(self):
        docs = self._cycle(_FakeCalDAV([self.SETTIMANALE]))
        date_viste = [self._date_of(t) for t in docs.values()]
        self.assertGreater(len(docs), 20, "una serie settimanale su oltre un anno")
        self.assertEqual(len(set(date_viste)), len(date_viste),
                         "due occorrenze con la stessa data: espansione sbagliata")
        self.assertEqual(len(set(docs)), len(docs))
        for doc_id in docs:
            self.assertRegex(doc_id, r"^calendar-yoga-\d{8}$")

    # -- 3. the single event must not change ---------------------------------

    def test_evento_singolo_conserva_doc_id_e_data(self):
        from datetime import date, timedelta
        giorno = date.today() + timedelta(days=10)
        ev = dict(self.SINGOLO, DTSTART=giorno.strftime("%Y%m%d"))
        docs = self._cycle(_FakeCalDAV([ev]))
        self.assertEqual(list(docs), ["calendar-notaio"],
                         "un evento non ricorrente non ha occorrenze: il suo "
                         "doc_id storico non deve cambiare, o il RAG ricicla "
                         "tutto il calendario a ogni rilascio")
        self.assertEqual(self._date_of(docs["calendar-notaio"]), giorno.isoformat())
        by_doc = {d["doc_id"]: d for d in self.ingested}
        self.assertEqual(by_doc["calendar-notaio"]["doc_date"], giorno.isoformat())

    # -- 4. ID stability across two cycles -----------------------------------

    def test_due_cicli_stessi_id_nessun_duplicato_nessuna_cancellazione(self):
        """The cycle runs every night. If the doc_ids were not deterministic,
        every night the RAG would gain a copy of every occurrence."""
        srv = _FakeCalDAV([self.COMPLEANNO, self.SETTIMANALE])
        primo = set(self._cycle(srv))
        self.ingested.clear()
        # Different CTag: the server says "something changed", so the REPORT is
        # really redone. With the same CTag the cycle would skip and the test
        # would prove nothing about document identity.
        srv.ctag = "ctag-2"
        secondo = self._cycle(srv)
        self.assertEqual(set(secondo), set(),
                         "contenuto identico: nulla da riembeddare")
        self.assertEqual(self.deleted, [],
                         "gli ID sono cambiati fra i due cicli: la potatura ha "
                         "cancellato documenti ancora vivi")
        self.assertEqual(set(self.known), primo)

    def test_ctag_invariato_salta_il_report(self):
        srv = _FakeCalDAV([self.COMPLEANNO])
        self._cycle(srv)
        n = len(srv.expand_requested)
        self._cycle(srv)
        self.assertEqual(len(srv.expand_requested), n,
                         "CTag invariato: il REPORT e' lavoro sprecato")

    # -- 5. all-day event ----------------------------------------------------

    def test_evento_tutto_il_giorno_conserva_la_data(self):
        """`DTSTART;VALUE=DATE:20260905` has no time: the parser must read the
        parameter without getting confused, and the date must not shift by a day
        because of a timezone applied where there is no instant."""
        srv = _FakeCalDAV([self.COMPLEANNO])
        docs = self._cycle(srv)
        for doc_id, testo in docs.items():
            self.assertRegex(testo, r"\nDate: \d{4}-09-05\b")
            self.assertTrue(doc_id.endswith("0905"), doc_id)

    # -- 6. a server that ignores expand must not poison the RAG -------------

    def test_rrule_non_espansa_viene_saltata_e_segnalata(self):
        """Not every CalDAV server implements `<C:expand>`. If we met one that
        ignores it, the master would arrive with the RRULE and the DTSTART of
        the first occurrence: indexing it would bring back exactly the 1990
        defect. Better a gap visible in the logs than a false date."""
        class _NoExpand(_FakeCalDAV):
            async def request(self, method, url, headers=None, content=None):
                if method == "REPORT":
                    content = (content or "").replace("<c:expand", "<c:ignorato")
                return await super().request(method, url, headers, content)

        docs = self._cycle(_NoExpand([self.COMPLEANNO]))
        self.assertEqual(docs, {})
        self.assertTrue(any("RRULE non espansa" in m for m in self.warnings.messages),
                        self.warnings.messages)


class TestCalendarioPerUtente(unittest.TestCase):

    RIUNIONE = {"UID": "riunione", "SUMMARY": "Riunione di condominio",
                "DTSTART": "", "LOCATION": "portineria"}
    YOGA = {"UID": "yoga-bob", "SUMMARY": "Corso di yoga",
            "DTSTART": "", "LOCATION": "palestra"}
    CENA = {"UID": "cena", "SUMMARY": "Cena di famiglia", "DTSTART": ""}

    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.dir = self._tmp.name
        _repoint(CALU_ING, self.dir)
        self.addCleanup(self._tmp.cleanup)
        self.ingested: list = []      # {doc_id, user, text}
        self.deleted: list = []       # (doc_id, user)
        self.md_deleted: list = []    # (doc_id, user)
        self.known: dict = {}         # doc_id -> {user: hash}

        async def _ingest(text, source, title, doc_id="", file_type="text",
                          content_hash="", user="", ocr_metadata=None,
                          doc_date="", meta=None, pages=None):
            self.ingested.append({"doc_id": doc_id, "user": user, "text": text,
                                  "doc_date": doc_date})
            self.known.setdefault(doc_id, {})[user] = f"{content_hash}\0v1"
            return True

        async def _fetch_known(source, only_user=""):
            # Honors `only_user`, like the real one: a stub that ignored it
            # would turn exactly the defect we are avoiding green.
            out: dict = {}
            for doc_id, owners in self.known.items():
                sub = {u: h for u, h in owners.items() if not only_user or u == only_user}
                if sub:
                    out[doc_id] = sub
            return out

        async def _delete_known_owners(doc_id, source, known):
            for u in list((known.get(doc_id) or {})):
                self.deleted.append((doc_id, u))
                self.known.get(doc_id, {}).pop(u, None)
            if not self.known.get(doc_id):
                self.known.pop(doc_id, None)
            return 1

        def _delete_md(source, doc_id, user=""):
            self.md_deleted.append((doc_id, user))

        self.patch("rag_ingest", _ingest)
        self.patch("rag_fetch_known", _fetch_known)
        self.patch("rag_delete_known_owners", _delete_known_owners)
        self.patch("delete_markdown", _delete_md)
        self.warnings = _WarningCollector()
        CALU_ING.log.addHandler(self.warnings)
        self.addCleanup(CALU_ING.log.removeHandler, self.warnings)
        self.errors = _ErrorCollector()
        CALU_ING.log.addHandler(self.errors)
        self.addCleanup(CALU_ING.log.removeHandler, self.errors)

    def patch(self, name, value):
        old = getattr(CALU_ING, name)
        setattr(CALU_ING, name, value)
        self.addCleanup(setattr, CALU_ING, name, old)
        return value

    def registry(self, caldav: dict, nextcloud: dict | None = None):
        """Replaces the connection registry (which has no network in tests)."""
        nc = nextcloud or {}

        def _connections(service):
            src = caldav if service == "caldav" else (nc if service == "nextcloud" else {})
            return sorted(src.items())

        self.patch("connections", _connections)

    def cycle(self, farm):
        self.patch("httpx", farm)
        _run(CALU_ING.ingest_calendar())
        self.assertEqual(self.errors.messages, [], "l'ingest ha loggato un errore")
        return self.ingested

    @staticmethod
    def _day(offset: int) -> str:
        from datetime import date, timedelta
        return (date.today() + timedelta(days=offset)).strftime("%Y%m%d")

    def _srv(self, evento, user, ctag="ctag-1", home=None, cal=None):
        home = home or f"/remote.php/dav/calendars/{user}/"
        return _FakeCalDAV([dict(evento, DTSTART=self._day(10))], ctag=ctag,
                           home=home, cal=cal or f"{home}personal/")

    def owners_of(self, doc_id: str) -> set:
        return {d["user"] for d in self.ingested if d["doc_id"] == doc_id}

    # -- 1. two users, two calendars -----------------------------------------

    def test_due_utenti_ognuno_esce_con_le_proprie_credenziali(self):
        """The starting inconsistency: the connector was `per_user` in the
        catalog and single-account in the code. Each user must query their OWN
        server, and their events must stay theirs."""
        self.registry({
            "alice": {"url": "http://nc-a.example", "user": "alice", "password": "pw-e"},
            "bob": {"url": "http://nc-b.example", "user": "bob", "password": "pw-c"},
        })
        farm = _CalDAVFarm({
            ("alice", "pw-e"): self._srv(self.RIUNIONE, "alice"),
            ("bob", "pw-c"): self._srv(self.YOGA, "bob"),
            # the historical fallback keeps running on the global Nextcloud account
            ("admin", "segreto"): self._srv(self.CENA, "admin"),
        })
        self.cycle(farm)
        self.assertEqual(self.owners_of("calendar-riunione"), {"alice"})
        self.assertEqual(self.owners_of("calendar-yoga-bob"), {"bob"})
        self.assertEqual(self.owners_of("calendar-cena"), {"family"})
        self.assertEqual(set(farm.seen_auth),
                         {("alice", "pw-e"), ("bob", "pw-c"), ("admin", "segreto")})

    def test_un_utente_non_configurato_non_ferma_gli_altri(self):
        """A connection with no credentials (neither CalDAV nor Nextcloud) must
        be skipped with a log line, not inherit the shared account: someone
        else's events attributed to her would be worse than a gap."""
        self.registry({
            "alice": {"url": "http://nc-a.example", "user": "alice", "password": "pw-e"},
            "bob": {"days_back": "10"},          # saved by the UI, never filled in
        })
        farm = _CalDAVFarm({
            ("alice", "pw-e"): self._srv(self.RIUNIONE, "alice"),
            ("admin", "segreto"): self._srv(self.CENA, "admin"),
        })
        self.cycle(farm)
        self.assertEqual({d["user"] for d in self.ingested}, {"alice", "family"})
        self.assertNotIn("bob", {a[0] for a in farm.seen_auth})

    def test_credenziali_vuote_ripiegano_sul_nextcloud_dello_stesso_utente(self):
        """What the URL field's help text promises ("on Nextcloud leave empty
        to reuse the Nextcloud credentials"), read per user now that Nextcloud
        is per-account too."""
        self.registry(
            caldav={"bob": {"days_back": "10"}},
            nextcloud={"bob": {"url": "http://nc-b.example", "user": "bob",
                                  "password": "pw-c"}})
        farm = _CalDAVFarm({
            ("bob", "pw-c"): self._srv(self.YOGA, "bob"),
            ("admin", "segreto"): self._srv(self.CENA, "admin"),
        })
        self.cycle(farm)
        self.assertEqual(self.owners_of("calendar-yoga-bob"), {"bob"})

    # -- 2. the empty registry is the PRODUCTION case -------------------------

    def test_registro_vuoto_si_comporta_come_prima(self):
        """On an existing installation `/v1/internal/connections/caldav`
        answers `{"users":{}}` and the compose file does not define CALDAV_DAYS_*,
        so `connections("caldav")` returns an EMPTY list. Merely iterating over
        it would silently switch off the ingest of all existing documents."""
        self.registry({})
        farm = _CalDAVFarm({("admin", "segreto"): self._srv(self.CENA, "admin")})
        self.cycle(farm)
        self.assertEqual(self.owners_of("calendar-cena"), {"family"},
                         "registro vuoto: deve restare il comportamento storico, "
                         "credenziali globali di Nextcloud e owner CALDAV_OWNER")

    def test_il_primo_utente_configurato_non_spegne_il_calendario_storico(self):
        """If the fallback entry disappeared as soon as the registry gets
        populated, the first connection saved from the UI would become a mass
        deletion: no pass would refresh the `family` documents any more, and
        the next cycle's pruning would remove them."""
        self.registry({"bob": {"url": "http://nc-b.example", "user": "bob",
                                  "password": "pw-c"}})
        farm = _CalDAVFarm({
            ("bob", "pw-c"): self._srv(self.YOGA, "bob"),
            ("admin", "segreto"): self._srv(self.CENA, "admin"),
        })
        self.cycle(farm)
        self.assertEqual(self.owners_of("calendar-cena"), {"family"})

    # -- 3. the per-collection watermark, which is the worst case -------------

    def test_watermark_indipendenti_anche_a_href_e_ctag_identici(self):
        """The CTag is a property of the COLLECTION, not of the person.

        Two different Nextcloud servers expose the same href
        `/remote.php/dav/calendars/admin/personal/` and generate CTags from the
        same formula, so the case where href *and* CTag coincide is normal, not
        a lab artifact. With an owner-less state key the first pass writes the
        CTag and the second reads it back, believes it is up to date and skips
        the REPORT: the second user's calendar never reaches the RAG, and there
        is no error anywhere because a skipped REPORT is the happy path."""
        href = "/remote.php/dav/calendars/admin/"
        self.registry({
            "alice": {"url": "http://nc-a.example", "user": "alice", "password": "pw-e"},
            "bob": {"url": "http://nc-b.example", "user": "bob", "password": "pw-c"},
        })
        a = self._srv(self.RIUNIONE, "alice", ctag="sync/42", home=href)
        b = self._srv(self.YOGA, "bob", ctag="sync/42", home=href)
        farm = _CalDAVFarm({("alice", "pw-e"): a, ("bob", "pw-c"): b,
                            ("admin", "segreto"): self._srv(self.CENA, "admin")})
        self.cycle(farm)
        self.assertEqual(self.owners_of("calendar-riunione"), {"alice"})
        self.assertEqual(self.owners_of("calendar-yoga-bob"), {"bob"},
                         "il CTag di un utente ha fatto saltare il REPORT dell'altro")
        chiavi = [k for k in CALU_ING.load_state() if k.startswith("calendar:ctag:")]
        self.assertEqual(len(chiavi), 3, chiavi)
        for k in chiavi:
            self.assertRegex(k, r"^calendar:ctag:v2:(alice|bob|family):/")

    def test_ctag_invariato_salta_solo_il_proprio_utente(self):
        self.registry({
            "alice": {"url": "http://nc-a.example", "user": "alice", "password": "pw-e"},
            "bob": {"url": "http://nc-b.example", "user": "bob", "password": "pw-c"},
        })
        a = self._srv(self.RIUNIONE, "alice", ctag="sync/1")
        b = self._srv(self.YOGA, "bob", ctag="sync/1")
        farm = _CalDAVFarm({("alice", "pw-e"): a, ("bob", "pw-c"): b,
                            ("admin", "segreto"): self._srv(self.CENA, "admin")})
        self.cycle(farm)
        self.assertEqual((len(a.reports), len(b.reports)), (1, 1))
        b.ctag = "sync/2"                      # only Bob changed something
        self.ingested.clear()
        self.cycle(farm)
        self.assertEqual(len(a.reports), 1, "REPORT rifatto su un CTag invariato")
        self.assertEqual(len(b.reports), 2, "CTag cambiato e REPORT non rifatto")

    # -- 4. document isolation, and pruning ----------------------------------

    def test_stesso_uid_su_due_utenti_resta_una_riga_per_utente(self):
        """A shared calendar gives the SAME UID to two people. The doc_ids
        coincide by construction (changing them would re-index the whole
        existing corpus) and isolation is the (doc_id, user) pair: that is how
        the RAG stores it, and how `rag_fetch_known` returns it."""
        self.registry({
            "alice": {"url": "http://nc-a.example", "user": "alice", "password": "pw-e"},
            "bob": {"url": "http://nc-b.example", "user": "bob", "password": "pw-c"},
        })
        farm = _CalDAVFarm({
            ("alice", "pw-e"): self._srv(self.CENA, "alice"),
            ("bob", "pw-c"): self._srv(self.CENA, "bob"),
            ("admin", "segreto"): self._srv(self.CENA, "admin"),
        })
        self.cycle(farm)
        self.assertEqual(self.owners_of("calendar-cena"), {"alice", "bob", "family"})
        self.assertEqual(set(self.known["calendar-cena"]),
                         {"alice", "bob", "family"})
        self.assertEqual(self.deleted, [], "nessuno doveva essere potato")

    def test_un_evento_cancellato_da_uno_resta_agli_altri(self):
        """The known trap of this codebase: pruning that does not filter by
        user deletes other people's documents. Here Bob's calendar loses the
        event and Alice's does not."""
        self.registry({
            "alice": {"url": "http://nc-a.example", "user": "alice", "password": "pw-e"},
            "bob": {"url": "http://nc-b.example", "user": "bob", "password": "pw-c"},
        })
        e = self._srv(self.CENA, "alice", ctag="sync/1")
        c = self._srv(self.CENA, "bob", ctag="sync/1")
        farm = _CalDAVFarm({("alice", "pw-e"): e, ("bob", "pw-c"): c,
                            ("admin", "segreto"): self._srv(self.CENA, "admin", ctag="sync/1")})
        self.cycle(farm)
        self.assertEqual(set(self.known["calendar-cena"]),
                         {"alice", "bob", "family"})
        c.events = []                 # Bob deletes the dinner from his calendar
        c.ctag = "sync/2"
        self.ingested.clear()
        self.cycle(farm)
        self.assertEqual(self.deleted, [("calendar-cena", "bob")],
                         "la potatura ha superato il confine fra utenti")
        self.assertEqual(set(self.known["calendar-cena"]), {"alice", "family"})
        self.assertEqual(self.md_deleted, [("calendar-cena", "bob")],
                         "lo specchio Markdown va cancellato solo per il "
                         "proprietario in corso, non con un jolly su tutti")

    def test_la_finestra_e_per_utente(self):
        """`days_back`/`days_forward` were catalog fields the module never read:
        the window came only from the environment variables."""
        self.registry({"bob": {"url": "http://nc-b.example", "user": "bob",
                                  "password": "pw-c", "days_forward": "3"}})
        lontano = _FakeCalDAV([dict(self.YOGA, DTSTART=self._day(10))],
                              home="/remote.php/dav/calendars/bob/")
        farm = _CalDAVFarm({("bob", "pw-c"): lontano,
                            ("admin", "segreto"): self._srv(self.CENA, "admin")})
        self.cycle(farm)
        self.assertEqual(self.owners_of("calendar-yoga-bob"), set(),
                         "un evento fra 10 giorni non entra in una finestra di 3")


if __name__ == "__main__":
    unittest.main(verbosity=2)
