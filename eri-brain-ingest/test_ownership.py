# SPDX-License-Identifier: MPL-2.0
"""Chi possiede cosa: le correzioni di etichettatura dell'audit multi-utente
del 2026-10-11 (finding 9, 13, 15, 26), guidate da capo a fondo sui
connettori veri con server finti — nessuna rete, nessun database.

    cd eri-brain-ingest && python -m pytest test_ownership.py -q

Ogni caso fissa un default che prima condivideva dati con tutti (calendario e
SiYuan a `family`, Paperless non taggato all'utente primario anche se di
un altro, fatti distillati rimasti al vecchio proprietario) e l'opt-in
esplicito che invece deve ancora poterli condividere.
"""
from __future__ import annotations

import re
import unittest
from tempfile import TemporaryDirectory

from test_support import (_FakeResponse, _repoint, _run, _ErrorCollector,
                         _WarningCollector, load_ingest)

NC_ENV = dict(NEXTCLOUD_URL="http://nc.example", NEXTCLOUD_USER="admin",
              NEXTCLOUD_PASSWORD="segreto", INGEST_USER="alice")


# ── Calendario ──────────────────────────────────────────────────────────────

class _MultiCalDAV:
    """Un account CalDAV con PIU' collezioni, ognuna col suo display name."""

    HOME = "/remote.php/dav/calendars/admin/"

    def __init__(self, cals: dict):
        # {segmento: (display name, [eventi (uid, summary)])}
        self.cals = cals

    def AsyncClient(self, *a, **k):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    @staticmethod
    def _day(offset=10):
        from datetime import date, timedelta
        return (date.today() + timedelta(days=offset)).strftime("%Y%m%d")

    async def request(self, method, url, headers=None, content=None):
        if method == "PROPFIND":
            body = (f"<d:response><d:href>{self.HOME}</d:href>"
                    "<d:resourcetype><d:collection/></d:resourcetype></d:response>")
            for seg, (name, _evs) in self.cals.items():
                body += (f"<d:response><d:href>{self.HOME}{seg}/</d:href>"
                         f"<d:displayname>{name}</d:displayname>"
                         f"<cs:getctag>ctag-{seg}</cs:getctag></d:response>")
            return _FakeResponse("<d:multistatus>" + body + "</d:multistatus>")
        assert method == "REPORT", method
        seg = url.rstrip("/").rsplit("/", 1)[-1]
        data = ""
        for uid, summary in self.cals[seg][1]:
            data += ("<c:calendar-data>BEGIN:VCALENDAR\nBEGIN:VEVENT\n"
                     f"UID:{uid}\nSUMMARY:{summary}\nDTSTART;VALUE=DATE:{self._day()}\n"
                     "LOCATION:da qualche parte\nEND:VEVENT\nEND:VCALENDAR</c:calendar-data>")
        return _FakeResponse("<d:multistatus>" + data + "</d:multistatus>")


SERVER = {"personal": ("Personal", [("visita", "Visita medica di Alice")]),
          "famiglia": ("Famiglia", [("cena", "Cena di famiglia dai nonni")])}


class _CalendarCase(unittest.TestCase):
    ENV: dict = {}

    def setUp(self):
        self.mod = load_ingest(**{**NC_ENV, **self.ENV})
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        _repoint(self.mod, self._tmp.name)
        self.known: dict = {}
        self.ingested: list = []
        self.deleted: list = []
        self.purged: list = []

        async def _ingest(text, source, title, doc_id="", file_type="text",
                          content_hash="", user="", ocr_metadata=None,
                          doc_date="", meta=None, pages=None):
            self.ingested.append((doc_id, user))
            self.known.setdefault(doc_id, {})[user] = f"{content_hash}\0v1"
            return True

        async def _fetch_known(source, only_user=""):
            out = {}
            for d, owners in self.known.items():
                sub = {u: h for u, h in owners.items() if not only_user or u == only_user}
                if sub:
                    out[d] = sub
            return out

        async def _delete(doc_id, source, user=None):
            self.deleted.append((doc_id, user))
            self.known.get(doc_id, {}).pop(user, None)
            return 1

        async def _purge(source, doc_id, user):
            self.purged.append((doc_id, user))
            return 0

        for name, fn in (("rag_ingest", _ingest), ("rag_fetch_known", _fetch_known),
                         ("rag_delete", _delete), ("purge_distilled", _purge),
                         ("connections", lambda service: [])):
            setattr(self.mod, name, fn)
        self.mod.httpx = _MultiCalDAV(SERVER)
        self.errors = _ErrorCollector()
        self.mod.log.addHandler(self.errors)
        self.addCleanup(self.mod.log.removeHandler, self.errors)

    def cycle(self):
        _run(self.mod.ingest_calendar())
        self.assertEqual(self.errors.messages, [])

    def owners(self):
        return {d: set(o) for d, o in self.known.items() if o}


class TestCalendarioDefault(_CalendarCase):
    """Finding 9: senza configurazione l'agenda dell'account admin e' sua."""

    def test_caldav_owner_default_e_l_utente_primario(self):
        self.assertEqual(self.mod.CALDAV_OWNER, "alice")

    def test_nessuna_collezione_e_di_famiglia_senza_allowlist(self):
        self.cycle()
        self.assertEqual(self.owners(), {"calendar-visita": {"alice"},
                                         "calendar-cena": {"alice"}})

    def test_i_194_eventi_family_tornano_a_alice(self):
        """Un evento ancora indicizzato come `family` (CALDAV_OWNER=family di
        prima) non resta li': lo scope condiviso non ha un giro suo, quindi lo
        governa il giro del proprietario — lo sposta, non lo duplica."""
        self.known["calendar-cena"] = {"family": "vecchio\0v1"}
        self.known["calendar-sparito"] = {"family": "vecchio\0v1"}
        self.cycle()
        self.assertEqual(self.owners()["calendar-cena"], {"alice"})
        self.assertIn(("calendar-cena", "family"), self.deleted)
        self.assertIn(("calendar-sparito", "family"), self.deleted)


class TestCalendarioAllowlist(_CalendarCase):
    ENV = {"CALDAV_FAMILY_CALENDARS": "Famiglia"}

    def test_solo_la_collezione_in_allowlist_va_a_family(self):
        self.cycle()
        self.assertEqual(self.owners(), {"calendar-visita": {"alice"},
                                         "calendar-cena": {"family"}})

    def test_spostamento_da_alice_a_family_cancella_la_copia_vecchia(self):
        self.known["calendar-cena"] = {"alice": "x\0v1"}
        self.cycle()
        self.assertIn(("calendar-cena", "alice"), self.deleted)
        self.assertEqual(self.owners()["calendar-cena"], {"family"})

    def test_family_obsoleto_viene_potato_dal_giro_del_proprietario(self):
        self.known["calendar-sparito"] = {"family": "x\0v1"}
        self.cycle()
        self.assertIn(("calendar-sparito", "family"), self.deleted)

    def test_allowlist_tolta_riporta_l_evento_a_alice(self):
        self.cycle()
        self.mod.CALDAV_FAMILY_CALENDARS = frozenset()
        self.cycle()
        self.assertEqual(self.owners()["calendar-cena"], {"alice"})
        self.assertIn(("calendar-cena", "family"), self.deleted)

    def test_lo_scope_condiviso_con_calendario_proprio_disattiva_l_allowlist(self):
        def _conns(service):
            if service == "caldav":
                return [("family", {"url": "http://nc.example", "user": "admin",
                                    "password": "segreto"})]
            return []
        self.mod.connections = _conns
        self.cycle()
        # il giro di alice ignora l'allowlist: la sua copia resta sua (quella
        # di `family` viene dal giro del calendario proprio di family)
        self.assertIn(("calendar-cena", "alice"), self.ingested)


# ── Paperless ───────────────────────────────────────────────────────────────

class _FakePaperless:
    def __init__(self, docs, users_ok=True):
        self.docs = docs
        self.users_ok = users_ok
        self.calls: list = []

    def AsyncClient(self, *a, **k):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def get(self, url, params=None, headers=None):
        self.calls.append(url)

        class R:
            def __init__(self, body, code=200):
                self._b, self.status_code = body, code

            def json(self):
                return self._b

            def raise_for_status(self):
                if self.status_code >= 400:
                    raise RuntimeError(f"HTTP {self.status_code}")

        if url.startswith("/api/tags/"):
            return R({"results": [{"id": 1, "name": "famiglia"}, {"id": 2, "name": "bolletta"}]})
        if url.startswith("/api/correspondents/"):
            return R({"results": [{"id": 1, "name": "acme"}], "next": None})
        if url.startswith("/api/document_types/"):
            return R({"results": [{"id": 1, "name": "invoice"}], "next": None})
        if url.startswith("/api/users/"):
            if not self.users_ok:
                return R({}, 403)
            return R({"results": [{"id": 10, "username": "admin"},
                                  {"id": 11, "username": "bob.c"},
                                  {"id": 12, "username": "ospite"}], "next": None})
        if url.startswith("/api/ui_settings/"):
            return R({"user": {"id": 10, "username": "admin"}})
        if url.startswith("/api/documents/"):
            return R({"results": self.docs, "next": None})
        raise AssertionError(url)


TESTO = "Documento di prova con abbastanza testo da essere indicizzato davvero. " * 3


class TestPaperlessProprietario(unittest.TestCase):
    """Finding 15: Paperless instrada per proprietario, i tag sono un override,
    un proprietario sconosciuto va in quarantena — mai a qualcun altro."""

    def setUp(self):
        self.mod = load_ingest(PAPERLESS_URL="http://pl.example", PAPERLESS_TOKEN="tok",
                               INGEST_USER="alice", PAPERLESS_USER_MAP="bob=bob.c",
                               PAPERLESS_TAG_USERS="family=famiglia")
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        _repoint(self.mod, self._tmp.name)
        self.known: dict = {}
        self.ingested: list = []
        self.deleted: list = []
        self.purged: list = []

        async def _ingest(text, source, title, doc_id="", file_type="text",
                          content_hash="", user="", ocr_metadata=None,
                          doc_date="", meta=None, pages=None):
            self.ingested.append((doc_id, user))
            return True

        async def _fetch_known(source, only_user=""):
            return {k: dict(v) for k, v in self.known.items()}

        async def _delete(doc_id, source, user=None):
            self.deleted.append((doc_id, user))
            return 1

        async def _purge(source, doc_id, user):
            self.purged.append((doc_id, user))
            return 2

        async def _noop(*a, **k):
            return None

        for name, fn in (("rag_ingest", _ingest), ("rag_fetch_known", _fetch_known),
                         ("rag_delete", _delete), ("purge_distilled", _purge),
                         ("enqueue_weekly_distill", _noop)):
            setattr(self.mod, name, fn)
        self.warnings = _WarningCollector()
        self.mod.log.addHandler(self.warnings)
        self.addCleanup(self.mod.log.removeHandler, self.warnings)

    def run_with(self, docs, users_ok=True):
        self.mod.httpx = _FakePaperless(docs, users_ok)
        _run(self.mod.ingest_paperless())
        return dict(self.ingested)

    def doc(self, i, owner, tags=()):
        return {"id": i, "title": f"doc{i}", "content": TESTO + str(i), "owner": owner,
                "tags": list(tags), "modified": "2026-10-01T00:00:00Z"}

    def test_instradamento(self):
        got = self.run_with([self.doc(1, 10), self.doc(2, 11), self.doc(3, None),
                             self.doc(4, 11, tags=[1]), self.doc(5, 12)])
        self.assertEqual(got.get("paperless:1"), "alice")      # account del token
        self.assertEqual(got.get("paperless:2"), "bob")      # proprietario mappato
        self.assertEqual(got.get("paperless:3"), "alice")      # nessun proprietario
        self.assertEqual(got.get("paperless:4"), "family")      # tag = override
        self.assertNotIn("paperless:5", got)                    # quarantena
        self.assertTrue(any("quarantena" in m for m in self.warnings.messages))

    def test_quarantena_toglie_la_copia_vecchia_e_i_distillati(self):
        self.known["paperless:5"] = {"alice": "h\0v1"}
        self.run_with([self.doc(5, 12)])
        self.assertIn(("paperless:5", "alice"), self.deleted)
        self.assertIn(("paperless:5", "alice"), self.purged)

    def test_cambio_proprietario_ripulisce_i_fatti_del_precedente(self):
        """Finding 26: il fatto distillato del vecchio proprietario non resta."""
        self.known["paperless:2"] = {"alice": "h\0v1"}
        self.run_with([self.doc(2, 11)])
        self.assertIn(("paperless:2", "alice"), self.purged)
        self.assertEqual(dict(self.ingested)["paperless:2"], "bob")

    def test_utenti_illeggibili_saltano_il_ciclo_senza_toccare_niente(self):
        self.known["paperless:2"] = {"alice": "h\0v1"}
        got = self.run_with([self.doc(2, 11)], users_ok=False)
        self.assertEqual(got, {})
        self.assertEqual(self.deleted, [])
        self.assertEqual(self.purged, [])

    def test_cambio_regole_forza_una_scansione_completa(self):
        self.run_with([self.doc(1, 10)])
        st = self.mod.load_state()["_sync"]["paperless"]
        self.assertTrue(st.get("routing"))
        self.mod.PAPERLESS_USER_MAP = {"admin": "family"}
        self.ingested.clear()
        pl = _FakePaperless([self.doc(1, 10)])
        self.mod.httpx = pl
        _run(self.mod.ingest_paperless())
        # nessun modified__gte: e' una scansione completa
        self.assertEqual(dict(self.ingested).get("paperless:1"), "family")


# ── SiYuan ──────────────────────────────────────────────────────────────────

class TestSiYuanDefault(unittest.TestCase):

    def test_taccuino_non_mappato_va_all_utente_primario(self):
        mod = load_ingest(INGEST_USER="alice")
        self.assertEqual(mod.SIYUAN_OWNER, "alice")

    def test_mappa_illeggibile_salta_il_ciclo(self):
        """Con la mappa vuota ogni taccuino `family` verrebbe rietichettato al
        primo errore transitorio di eri-brain-api: meglio saltare il giro."""
        mod = load_ingest(SIYUAN_URL="http://siyuan.example", SIYUAN_TOKEN="tok")
        fetched = []

        async def _routes():
            return None

        async def _fetch_known(source, only_user=""):
            fetched.append(source)
            return {}

        mod.siyuan_notebook_routes = _routes
        mod.rag_fetch_known = _fetch_known
        _run(mod.ingest_siyuan())
        self.assertEqual(fetched, [])


class TestSiYuanIngestOff(unittest.TestCase):
    def test_off_touches_nothing_and_never_purges(self):
        import os
        from unittest import mock
        mod = load_ingest(SIYUAN_URL="http://siyuan.example", SIYUAN_TOKEN="tok")
        calls = []

        async def _routes():
            calls.append("routes")
            return {}

        async def _fetch_known(source, only_user=""):
            calls.append("known")
            return {"siyuan:20260101000000-aaaaaaa": {}}

        async def _del(*a, **k):
            calls.append("delete")
            return 1

        mod.siyuan_notebook_routes = _routes
        mod.rag_fetch_known = _fetch_known
        mod.rag_delete_known_owners = _del
        with mock.patch.dict(os.environ, {"INGEST_SIYUAN": "off"}):
            _run(mod.ingest_siyuan())
        self.assertEqual(calls, [])


# ── fatti distillati ────────────────────────────────────────────────────────

class TestPurgeDistilled(unittest.TestCase):

    def test_evict_ripulisce_i_distillati_del_proprietario_precedente(self):
        mod = load_ingest()
        purged, deleted = [], []

        async def _purge(source, doc_id, user):
            purged.append((source, doc_id, user))
            return 1

        async def _delete(doc_id, source, user=None):
            deleted.append(user)
            return 1

        mod.purge_distilled = _purge
        mod.rag_delete = _delete
        mod.delete_markdown = lambda *a, **k: None
        _run(mod.evict_if_owner_changed({"d": {"family": "h", "alice": "h"}}, "d",
                                        "alice", "siyuan"))
        self.assertEqual(purged, [("siyuan", "d", "family")])
        self.assertEqual(deleted, ["family"])

    def test_purge_chiama_la_rotta_interna(self):
        mod = load_ingest()
        seen = {}

        class _C:
            def __init__(self, *a, **k):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *e):
                return False

            async def post(self, url, json=None):
                seen.update(url=url, body=json)

                class R:
                    def raise_for_status(self):
                        pass

                    def json(self):
                        return {"deleted": 3}
                return R()

        class _H:
            AsyncClient = _C
        mod.httpx = _H
        n = _run(mod.purge_distilled("paperless", "paperless:7", "family"))
        self.assertEqual(n, 3)
        self.assertTrue(re.search(r"/v1/internal/distilled/purge$", seen["url"]))
        self.assertEqual(seen["body"], {"user_id": "family", "source": "paperless",
                                        "doc_id": "paperless:7"})


if __name__ == "__main__":
    unittest.main()
