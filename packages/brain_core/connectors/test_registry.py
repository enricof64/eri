# SPDX-License-Identifier: MPL-2.0
"""Registry tests. No network, no database, no service imports.

    python3 packages/brain_core/connectors/test_registry.py
    python3 -m pytest packages/brain_core/connectors/test_registry.py

The parity test against the historical `shared/connectors.py` is gone with
that file: every service reads this package now.
"""

import importlib.util
import sys
import unittest
from pathlib import Path

# The package is not (yet) installed: it is imported from the path, as the
# container will do when `packages/` is mounted.
_HERE = Path(__file__).resolve().parent
_PACKAGES = _HERE.parents[1]                     # …/packages
_ROOT = _HERE.parents[2]                         # …/second-brain
if str(_PACKAGES) not in sys.path:
    sys.path.insert(0, str(_PACKAGES))

from brain_core.connectors import registry  # noqa: E402
from brain_core.connectors.base import (Connection, Connector,  # noqa: E402
                                        DocRef, Document, field)

# The document sources migrated from `shared/connectors.py`: they bring in
# documents, they have a pipeline, and they are the ones the parity comparison
# with the historical catalog applies to.
LEGACY_SOURCE_KEYS = {
    "nextcloud", "paperless", "siyuan", "affine", "monica", "dawarich",
    "immich", "wearables", "hinotes", "wealthfolio", "caldav", "hermes-push",
}

# The sources born directly here, which do not exist in the historical catalog
# and never will: `shared/connectors.py` is frozen, so parity excludes them by
# construction (see `TestParity`). They are also the only ones with
# `list()`/`fetch()` really implemented — see `TestNewConnectors`.
NEW_SOURCE_KEYS = {"linkding", "miniflux", "karakeep", "local_folder"}

# File providers (SPEC §784 block B): another place for the same kind of documents as Nextcloud; the access code is
# `brain_core.files`, the source is `ingest_core/sources/webdav.py`. Born here, outside parity with the old catalog.
FILE_PROVIDER_KEYS = {"webdav"}

SOURCE_KEYS = LEGACY_SOURCE_KEYS | NEW_SOURCE_KEYS | FILE_PROVIDER_KEYS

# Credentials-only connectors for a TOOL (not sources: no ingest, no
# documents). Per-user like the personal sources; born here, hence outside
# parity with the historical catalog. `mealie` = ERI Chef (SPEC §30.6):
# brain-assist hands chef-agent the token of whoever is speaking.
TOOL_KEYS = {"mealie", "pingvin",
             # SPEC §31.3/§31.4: the caller's own Home Assistant (brain-assist
             # home tools) and the services of ERI media (media-agent).
             "home_assistant", "jellyfin", "radarr", "sonarr", "prowlarr", "sabnzbd",
             "deluge", "aurral", "slskd", "navidrome", "jellyseerr", "audiobookshelf",
             # SPEC §32.4: the caller's own mailboxes (multi-account)
             "email",
             # SPEC §36: where the caller's tasks live (CalDAV / Vikunja)
             "tasks",
             # SPEC §989: where the caller's notes live (ERI's own store / Nextcloud Notes)
             "notes",
             # SPEC §96: the caller's FreshRSS feeds for ERI News
             "freshrss",
             # SPEC §640: the caller's own TRIP token (header mapped by the operator)
             "trip", "carddav"}

# Everything the historical catalog does not have.
NEW_KEYS = NEW_SOURCE_KEYS | TOOL_KEYS | FILE_PROVIDER_KEYS

# The models: they bring in nothing, they are what the brain thinks with. They
# sit in the catalog to inherit its forms, validation and masking, but no
# pipeline ever queries them — see `test_models_are_not_sources`.
MODEL_KEYS = {"llm", "embeddings"}

EXPECTED_KEYS = SOURCE_KEYS | MODEL_KEYS | TOOL_KEYS

# The perimeter of the historical catalog, the only one parity makes sense on.
LEGACY_KEYS = LEGACY_SOURCE_KEYS | MODEL_KEYS


class TestDiscovery(unittest.TestCase):

    def test_all_discovered(self):
        self.assertEqual(set(registry.CONNECTORS), EXPECTED_KEYS)
        self.assertEqual(len(registry.CONNECTORS), len(SOURCE_KEYS) + len(MODEL_KEYS) + len(TOOL_KEYS))

    def test_every_key_resolves_to_a_class(self):
        for key in registry.CONNECTORS:
            cls = registry.connector(key)
            self.assertTrue(cls is not None and issubclass(cls, Connector), key)
            self.assertEqual(cls.key, key)

    def test_reload_is_stable(self):
        before = dict(registry.CONNECTORS)
        self.assertEqual(registry.reload(), before)

    def test_scopes_are_valid(self):
        for key, meta in registry.CONNECTORS.items():
            self.assertIn(meta["scope"], (registry.SCOPE_PER_USER, registry.SCOPE_SHARED), key)

    def test_shared_sources_are_the_routed_ones(self):
        """Among the *sources*, shared and routed remain the same thing.

        A shared source serves everyone from a single credential, so it needs a
        rule saying whose each document is. The models are shared for a
        different reason — they are a property of the installation — and route
        nothing: they are excluded here and checked by
        `test_models_are_not_sources`.
        """
        shared_sources = set(registry.catalog(registry.SCOPE_SHARED)) - MODEL_KEYS
        self.assertEqual(shared_sources, {"paperless", "siyuan", "affine"})
        self.assertEqual(set(registry.catalog(registry.SCOPE_PER_USER)),
                         (SOURCE_KEYS | TOOL_KEYS) - shared_sources)

    def test_orders_do_not_collide(self):
        """`order` is the position in the settings: two connectors on the same
        number swap places at every discovery, following the filesystem order,
        and the page changes by itself between two restarts."""
        orders = {}
        for key, cls in registry.all_connectors().items():
            orders.setdefault(cls.order, []).append(key)
        collisions = {o: ks for o, ks in orders.items() if len(ks) > 1}
        self.assertFalse(collisions, f"order duplicati: {collisions}")

    def test_icons_are_a_single_character(self):
        """The icon is a character, not an asset: the UI prints it as is."""
        for key, meta in registry.CONNECTORS.items():
            self.assertEqual(len(meta["icon"]), 1, f"{key}: icona {meta['icon']!r}")

    def test_models_are_not_sources(self):
        """A model must not be mistakable for a source.

        If a model acquired `routing`, the UI would ask whom its documents
        belong to — which do not exist. And if `by_source` indexed it under a
        real source name, the ingest would try to import from a chat endpoint.
        """
        for key in MODEL_KEYS:
            meta = registry.CONNECTORS[key]
            self.assertEqual(meta["scope"], registry.SCOPE_SHARED, key)
            self.assertFalse(meta.get("routing"), f"{key} non instrada nulla")
            self.assertEqual(registry.source_name(key), key, key)
        self.assertFalse(MODEL_KEYS & SOURCE_KEYS)

    def test_field_types_are_known(self):
        from brain_core.connectors.base import FIELD_TYPES
        for key, meta in registry.CONNECTORS.items():
            for f in meta["fields"]:
                self.assertIn(f["type"], FIELD_TYPES, f"{key}.{f['key']}")

    def test_renamed_env_reads_the_legacy_name(self):
        self.assertEqual(registry.CONNECTORS["hermes-push"]["env"],
                         {"url": "ERI_PUSH_URL", "secret": "ERI_PUSH_SECRET"})
        old = {"HERMES_PUSH_URL": "http://old", "HERMES_PUSH_SECRET": "s"}
        self.assertEqual(registry.getenv("ERI_PUSH_URL", old), "http://old")
        self.assertEqual(registry.getenv("ERI_PUSH_URL", {**old, "ERI_PUSH_URL": "http://new"}), "http://new")
        self.assertEqual(registry.getenv("ERI_PUSH_SECRET", {}), "")
        self.assertEqual(registry.getenv("MEALIE_TOKEN", {"MEALIE_TOKEN": "t"}), "t")

    def test_env_keys_reference_real_fields(self):
        for key, meta in registry.CONNECTORS.items():
            known = {f["key"] for f in meta["fields"]}
            self.assertTrue(set(meta["env"]) <= known,
                            f"{key}: env cita campi inesistenti {set(meta['env']) - known}")


class TestValidate(unittest.TestCase):

    def test_rejects_malformed_url(self):
        self.assertEqual(registry.validate("immich", {"url": "192.0.2.10:2283"}),
                         ["URL istanza: deve iniziare con http:// o https://"])
        self.assertEqual(registry.validate("immich", {"url": "ftp://host/x"}),
                         ["URL istanza: deve iniziare con http:// o https://"])

    def test_accepts_http_and_https(self):
        self.assertEqual(registry.validate("immich", {"url": "http://192.0.2.10:2283"}), [])
        self.assertEqual(registry.validate("immich", {"url": "https://immich.example"}), [])

    def test_rejects_non_numeric_int(self):
        self.assertEqual(registry.validate("dawarich", {"days": "sessanta"}),
                         ["Giorni da importare: deve essere un numero intero"])
        self.assertEqual(registry.validate("dawarich", {"days": "60"}), [])
        self.assertEqual(registry.validate("dawarich", {"days": 60}), [])

    def test_rejects_unknown_field(self):
        self.assertEqual(registry.validate("monica", {"api_key": "x"}),
                         ["campo non previsto per monica: api_key"])

    def test_rejects_unknown_service(self):
        self.assertEqual(registry.validate("notion", {"url": "http://x"}),
                         ["connettore sconosciuto: notion"])

    def test_empty_values_are_not_validated(self):
        """Emptying a field is a legitimate operation, not a format error."""
        self.assertEqual(registry.validate("dawarich", {"url": "", "days": None}), [])

    def test_reports_every_problem_at_once(self):
        problems = registry.validate("dawarich", {"url": "nope", "days": "x", "zzz": "1"})
        self.assertEqual(len(problems), 3, problems)


class TestMask(unittest.TestCase):

    def test_secret_is_shortened(self):
        out = registry.mask("monica", {"url": "http://monica:80", "token": "abcdefghijklmnop"})
        self.assertEqual(out["token"], "abcd…")
        self.assertEqual(out["url"], "http://monica:80")

    def test_short_secret_reveals_nothing(self):
        """Under 12 characters the stub would be a large part of the secret."""
        self.assertEqual(registry.mask("monica", {"token": "ab"})["token"], "…")
        self.assertEqual(registry.mask("monica", {"token": "abcdefghijk"})["token"], "…")

    def test_orphan_rows_masked_by_field_name(self):
        out = registry.mask("gone-connector", {"url": "http://x", "api_key": "abcdefghijklmnop",
                                               "password": "pw"})
        self.assertEqual(out, {"url": "http://x", "api_key": "abcd…", "password": "…"})

    def test_empty_and_non_string_secrets_untouched(self):
        self.assertEqual(registry.mask("monica", {"token": ""}), {"token": ""})
        self.assertEqual(registry.mask("monica", {"token": None}), {"token": None})

    def test_none_config(self):
        self.assertEqual(registry.mask("monica", None), {})

    def test_every_secret_field_is_masked(self):
        for key, meta in registry.CONNECTORS.items():
            secrets = [f["key"] for f in meta["fields"] if f["secret"]]
            cfg = {fk: "0123456789ab" for fk in secrets}
            masked = registry.mask(key, cfg)
            for fk in secrets:
                self.assertEqual(masked[fk], "0123…", f"{key}.{fk}")


class TestSources(unittest.TestCase):

    def test_renamed_sources(self):
        self.assertEqual(registry.source_name("caldav"), "calendar")
        self.assertEqual(registry.source_name("wealthfolio"), "wealth")

    def test_by_source_maps_back(self):
        index = registry.by_source()
        self.assertEqual(index["calendar"], "caldav")
        self.assertEqual(index["wealth"], "wealthfolio")
        self.assertEqual(index["nextcloud"], "nextcloud")
        self.assertNotIn("caldav", index)
        self.assertNotIn("wealthfolio", index)

    def test_source_names_are_unique(self):
        names = [registry.source_name(k) for k in registry.CONNECTORS]
        self.assertEqual(len(names), len(set(names)), "due connettori scrivono la stessa sorgente")

    def test_derived_sources_are_not_connectors(self):
        self.assertFalse(registry.DERIVED_SOURCES & set(registry.by_source()))


class TestMissingRequired(unittest.TestCase):

    def test_empty_config_lists_every_required_label(self):
        self.assertEqual(registry.missing_required("hinotes", {}),
                         ["URL istanza", "Email", "Password"])

    def test_complete_config_lists_nothing(self):
        self.assertEqual(registry.missing_required(
            "hinotes", {"url": "http://x", "email": "a@b.c", "password": "p"}), [])

    def test_optional_fields_never_appear(self):
        self.assertEqual(registry.missing_required(
            "monica", {"token": "t"}), [])


class TestBaseTypes(unittest.TestCase):

    def test_field_helper_shape(self):
        f = field("days", "Giorni", "int", default="7", help="quanti")
        self.assertEqual(f, {"key": "days", "label": "Giorni", "type": "int",
                             "required": False, "secret": False, "default": "7",
                             "placeholder": "", "help": "quanti"})
        self.assertTrue(field("t", "T", "secret")["secret"])

    def test_connection_readers_include_shared_users(self):
        conn = Connection(service="nextcloud", owner="Alice", shared_with=["Bob", "alice", ""])
        self.assertEqual(conn.readers, ["alice", "bob"])

    def test_connection_int_falls_back(self):
        conn = Connection(service="dawarich", owner="alice", config={"days": "x", "d2": "9"})
        self.assertEqual(conn.int_("days", 60), 60)
        self.assertEqual(conn.int_("d2", 60), 9)
        self.assertEqual(conn.int_("assente", 60), 60)

    def test_default_owner_is_the_account_owner(self):
        conn = Connection(service="immich", owner="alice")
        self.assertEqual(registry.instance("immich").owner(conn, DocRef("immich-2026-07-27")), "alice")
        self.assertEqual(registry.instance("immich").owner(
            conn, DocRef("x", owner_hint="bob")), "bob")

    def test_list_and_fetch_are_declared_but_not_implemented(self):
        """Until the pipeline is ported, the absence must be loud.

        It applies to the connectors awaiting migration from `eri-brain-ingest`. The
        ones born here really run, and calling them would open a network
        connection inside a suite that must stay offline: they are in
        `NEW_SOURCE_KEYS`.
        """
        import asyncio
        conn = Connection(service="immich", owner="alice")
        for key in set(registry.CONNECTORS) - NEW_SOURCE_KEYS:
            c = registry.instance(key)
            with self.assertRaises(NotImplementedError, msg=key):
                asyncio.run(c.list(conn))
            with self.assertRaises(NotImplementedError, msg=key):
                asyncio.run(c.fetch(conn, DocRef("x")))

    def test_tool_connectors_hold_only_credentials(self):
        """`mealie`: per-user, token required, URL optional (empty = the server's
        instance); the historical environment fallback applies only to the
        token, and /v1/internal/connections grants it to the primary user only."""
        meta = registry.CONNECTORS["mealie"]
        self.assertEqual(meta["scope"], registry.SCOPE_PER_USER)
        self.assertFalse(meta.get("routing"))
        self.assertEqual(registry.missing_required("mealie", {}), ["API token"])
        self.assertEqual(meta["env"], {"token": "MEALIE_TOKEN"})
        self.assertTrue(registry.is_secret("mealie", "token"))
        self.assertEqual(registry.mask("mealie", {"token": "abcdefghijkl"})["token"], "abcd…")

    def test_trip_is_one_token_per_person_without_a_fallback(self):
        """SPEC §640: `trip` holds the person's own TRIP token. Unlike Mealie it
        has NO environment fallback: the primary user's token is never lent to
        anybody, and nobody inherits it either."""
        meta = registry.CONNECTORS["trip"]
        self.assertEqual(meta["scope"], registry.SCOPE_PER_USER)
        self.assertEqual(meta["env"], {})
        self.assertFalse(meta.get("routing"))
        self.assertEqual([f["key"] for f in meta["fields"]], ["url", "token"])
        self.assertEqual(registry.missing_required("trip", {}), ["API token"])
        self.assertEqual(registry.missing_required("trip", {"token": "t"}), [])
        self.assertTrue(registry.is_secret("trip", "token"))
        self.assertFalse(registry.is_secret("trip", "url"))
        self.assertEqual(registry.mask("trip", {"token": "abcdefghijkl"})["token"], "abcd…")
        self.assertEqual(registry.validate("trip", {"url": "http://trip:8000", "token": "x"}), [])
        self.assertEqual(registry.validate("trip", {"url": "trip:8000"}),
                         ["URL istanza: deve iniziare con http:// o https://"])

    def test_caller_credential_connectors(self):
        """SPEC §31.3/§31.4: Home Assistant, Jellyfin and the ERI media
        services are per-person credential holders. No `env` mapping: their
        legacy keys live in brain-assist / media-agent, which apply them to the
        primary user only. Secrets masked; key-only services require the key."""
        for key in TOOL_KEYS - {"mealie", "email", "trip", "notes"}:      # email: test_email.py; notes: a choice, no credential
            meta = registry.CONNECTORS[key]
            self.assertEqual(meta["scope"], registry.SCOPE_PER_USER, key)
            self.assertEqual(meta["env"], {}, key)
            self.assertFalse(meta.get("routing"), key)
            self.assertEqual(registry.field_map(key)["url"]["type"], "url", key)
            secrets = [f["key"] for f in meta["fields"] if f["secret"]]
            self.assertTrue(secrets, key)
            for f in secrets:
                self.assertEqual(registry.mask(key, {f: "abcdefghijkl"})[f], "abcd…", key)
        self.assertEqual(registry.missing_required("home_assistant", {}),
                         ["Token di accesso a lunga durata"])
        self.assertEqual(registry.missing_required("radarr", {}), ["Chiave API"])
        self.assertEqual(registry.missing_required("deluge", {}), ["Password della web UI"])
        self.assertEqual(registry.missing_required("jellyfin", {}), [])   # key OR user+password
        self.assertEqual(sorted(registry.field_map("jellyfin")),
                         ["api_key", "password", "url", "username"])
        self.assertEqual(registry.validate("home_assistant", {"url": "ha.local"}),
                         ["URL istanza: deve iniziare con http:// o https://"])

    def test_probes_build_one_authenticated_request(self):
        """"Test" button (eri-brain-api sends it, reports only ok + status)."""
        I = registry.instance
        self.assertIsNone(I("home_assistant").probe({"token": "t"}))          # no URL: nothing
        self.assertEqual(I("home_assistant").probe({"url": "http://ha:8123/", "token": "t"}),
                         {"method": "GET", "url": "http://ha:8123/api/",
                          "headers": {"Authorization": "Bearer t"}})
        jf = I("jellyfin")
        self.assertEqual(jf.probe({"url": "http://jf", "api_key": "k"})["headers"], {"X-Emby-Token": "k"})
        login = jf.probe({"url": "http://jf", "username": "bob", "password": "p"})
        self.assertEqual((login["method"], login["json"]), ("POST", {"Username": "bob", "Pw": "p"}))
        self.assertEqual(I("radarr").probe({"url": "http://r", "api_key": "k"}),
                         {"method": "GET", "url": "http://r/api/v3/system/status",
                          "headers": {"X-Api-Key": "k"}})
        self.assertEqual(I("audiobookshelf").probe({"url": "http://a", "api_key": "k"})["headers"],
                         {"Authorization": "Bearer k"})
        sab = I("sabnzbd")
        self.assertFalse(sab.probe_ok(200, {"error": "API Key Incorrect"}))
        self.assertTrue(sab.probe_ok(200, {"queue": {}}))
        self.assertFalse(I("deluge").probe_ok(200, {"result": False, "error": None}))
        self.assertTrue(I("deluge").probe_ok(200, {"result": True}))
        nd = I("navidrome")
        self.assertNotIn("p", nd.probe({"url": "http://n", "username": "u", "password": "p"})["params"].values())
        self.assertFalse(nd.probe_ok(200, {"subsonic-response": {"status": "failed"}}))
        self.assertTrue(nd.probe_ok(200, {"subsonic-response": {"status": "ok"}}))
        self.assertNotIn("testable", registry.CONNECTORS["aurral"])
        self.assertNotIn("testable", registry.CONNECTORS["monica"])
        self.assertTrue(registry.CONNECTORS["home_assistant"]["testable"])

    def test_document_defaults(self):
        d = Document(ref_id="x", title="T", text="hello")
        self.assertEqual((d.file_type, d.content_hash, d.metadata), ("text", "", {}))


class TestNewConnectors(unittest.TestCase):
    """The connectors written directly here: metadata and pure transformations.

    No network and no httpx: `list()` and `fetch()` make the requests, but the
    part that can go wrong — what becomes a DocRef, what ends up in the indexed
    text — lives in module functions fed with fake JSON.
    """

    def test_they_are_all_per_user_and_documented(self):
        for key in NEW_SOURCE_KEYS:
            meta = registry.CONNECTORS[key]
            self.assertEqual(meta["scope"], registry.SCOPE_PER_USER, key)
            self.assertTrue(meta.get("docs"), f"{key}: manca il link alla documentazione")
            self.assertTrue(meta["summary"], key)
            self.assertFalse(meta.get("routing"), f"{key} è per-utente, non instrada")
            # A new connector does not inherit historical environment variables.
            self.assertEqual(meta["env"], {}, key)

    def test_only_url_and_token_are_required(self):
        """`required` is what makes a connector "incomplete" in the UI: an
        optional filter marked as required blocks whoever does not want to use it."""
        for key in NEW_SOURCE_KEYS - {"local_folder"}:
            self.assertEqual(registry.missing_required(key, {}),
                             ["Instance URL", "API token" if key == "linkding" else "API key"],
                             key)

    def test_local_folder_asks_only_for_a_folder(self):
        self.assertEqual(registry.missing_required("local_folder", {}), ["Folder"])

    def test_list_and_fetch_are_really_implemented(self):
        for key in NEW_SOURCE_KEYS:
            cls = registry.connector(key)
            self.assertIsNot(cls.list, Connector.list, key)
            self.assertIsNot(cls.fetch, Connector.fetch, key)

    def test_linkding_ref_and_document(self):
        from brain_core.connectors import linkding
        bookmark = {"id": 42, "url": "https://example.org/post",
                    "title": "", "website_title": "A post",
                    "description": "", "website_description": "What it is about",
                    "notes": "Why I saved it", "tag_names": ["reading", "python"],
                    "date_added": "2026-02-03T09:46:23.006313Z",
                    "date_modified": "2026-02-04T16:01:14.275335Z",
                    "is_archived": False, "unread": True}
        ref = linkding._bookmark_ref(bookmark)
        self.assertEqual(ref.ref_id, "linkding-42")
        self.assertEqual(ref.title, "A post")          # fallback on website_title
        self.assertEqual(ref.version, "2026-02-04T16:01:14.275335Z")
        self.assertEqual(ref.source_date, "2026-02-03")
        doc = linkding._bookmark_document(ref, bookmark)
        self.assertIn("Why I saved it", doc.text)
        self.assertIn("What it is about", doc.text)
        self.assertIn("Tags: reading, python", doc.text)
        self.assertEqual(doc.metadata["tags"], ["reading", "python"])
        self.assertTrue(doc.content_hash)

    def test_linkding_survives_a_bare_bookmark(self):
        """A bookmark with neither title nor description is normal: the URL remains."""
        from brain_core.connectors import linkding
        bookmark = {"id": 7, "url": "https://example.org/x"}
        ref = linkding._bookmark_ref(bookmark)
        self.assertEqual(ref.title, "https://example.org/x")
        self.assertEqual(ref.version, "")
        self.assertEqual(linkding._bookmark_document(ref, bookmark).text,
                         "https://example.org/x")

    def test_miniflux_strips_html(self):
        from brain_core.connectors import miniflux
        html = ("<div><script>evil()</script><h1>Titolo</h1>"
                "<p>Primo &amp; secondo.</p><p>Terzo</p><ul><li>a</li><li>b</li></ul>")
        text = miniflux._strip_html(html)
        self.assertNotIn("evil", text)
        self.assertIn("Primo & secondo.", text)
        self.assertEqual(text.splitlines()[0], "Titolo")
        self.assertIn("a", text.splitlines())

    def test_miniflux_ref_and_document(self):
        from brain_core.connectors import miniflux
        entry = {"id": 1234, "title": "An article", "url": "https://ex.org/a",
                 "published_at": "2026-01-05T08:00:00Z",
                 "changed_at": "2026-01-06T08:00:00Z",
                 "content": "<p>Body text</p>", "author": "Someone",
                 "starred": True, "feed": {"id": 3, "title": "A feed"}}
        ref = miniflux._entry_ref(entry)
        self.assertEqual((ref.ref_id, ref.version, ref.source_date),
                         ("miniflux-1234", "2026-01-06T08:00:00Z", "2026-01-05"))
        doc = miniflux._entry_document(ref, entry)
        self.assertIn("Body text", doc.text)
        self.assertIn("Feed: A feed", doc.text)
        self.assertTrue(doc.metadata["starred"])

    def test_miniflux_document_from_the_cached_payload(self):
        """`fetch()` reuses the content already downloaded by `list()`: same text."""
        from brain_core.connectors import miniflux
        entry = {"id": 9, "title": "T", "url": "https://ex.org/9",
                 "published_at": "2026-01-05T08:00:00Z", "changed_at": "",
                 "content": "<p>Cached</p>", "feed": {"title": "F"}}
        ref = miniflux._entry_ref(entry)
        self.assertEqual(miniflux._entry_document(ref, {"url": ref.url}).text,
                         miniflux._entry_document(ref, entry).text)

    def test_karakeep_ref_falls_back_to_created_at(self):
        from brain_core.connectors import karakeep
        bookmark = {"id": "abc123", "title": None, "createdAt": "2026-03-01T10:00:00Z",
                    "modifiedAt": None,
                    "content": {"type": "link", "url": "https://ex.org/p",
                                "title": "Crawled title"}}
        ref = karakeep._bookmark_ref(bookmark)
        self.assertEqual(ref.ref_id, "karakeep-abc123")
        self.assertEqual(ref.title, "Crawled title")
        self.assertEqual(ref.version, "2026-03-01T10:00:00Z")
        self.assertEqual(ref.source_date, "2026-03-01")
        self.assertEqual(ref.url, "https://ex.org/p")

    def test_karakeep_document_includes_note_and_highlights(self):
        from brain_core.connectors import karakeep
        bookmark = {"id": "abc123", "title": "Saved", "createdAt": "2026-03-01T10:00:00Z",
                    "note": "My note", "summary": "A summary", "archived": False,
                    "tags": [{"id": "t1", "name": "ideas"}, "loose-string"],
                    "content": {"type": "link", "url": "https://ex.org/p",
                                "description": "Site description",
                                "htmlContent": "<p>not indexed</p>"}}
        ref = karakeep._bookmark_ref(bookmark)
        doc = karakeep._bookmark_document(ref, bookmark, [
            {"text": "a passage", "note": "why"}, {"text": "", "note": "ignored"}])
        self.assertIn("My note", doc.text)
        self.assertIn("A summary", doc.text)
        self.assertIn("Site description", doc.text)
        self.assertIn("> a passage — why", doc.text)
        self.assertNotIn("not indexed", doc.text)      # l'HTML crawled resta fuori
        self.assertNotIn("ignored", doc.text)          # highlight without text
        self.assertEqual(doc.metadata["tags"], ["ideas", "loose-string"])
        self.assertEqual(doc.metadata["highlights"], 2)

    def test_karakeep_text_note_keeps_its_body(self):
        from brain_core.connectors import karakeep
        bookmark = {"id": "n1", "createdAt": "2026-03-02T10:00:00Z",
                    "content": {"type": "text", "text": "Just a thought."}}
        ref = karakeep._bookmark_ref(bookmark)
        self.assertEqual(ref.title, "n1")              # nessun titolo: resta l'id
        self.assertIn("Just a thought.", karakeep._bookmark_document(ref, bookmark, []).text)

    def test_bool_fields_accept_what_validate_accepts(self):
        """Flags arrive from the UI as strings, in several spellings: `validate()`
        accepts them all, so the connector must read them all."""
        from brain_core.connectors import karakeep
        for value, expected in (("true", True), ("1", True), ("si", True),
                                ("false", False), ("0", False), ("", False)):
            conn = Connection(service="karakeep", owner="alice",
                              config={"highlights": value})
            self.assertEqual(karakeep._flag(conn, "highlights"), expected, value)
            self.assertEqual(registry.validate("karakeep", {"highlights": value}), [])


class TestFreshRSS(unittest.TestCase):
    """FreshRSS: per-user RSS feed reader for ERI News (SPEC §96)."""

    def test_catalog_contains_freshrss(self):
        self.assertIn("freshrss", registry.CONNECTORS)

    def test_freshrss_scope_and_consumers(self):
        meta = registry.CONNECTORS["freshrss"]
        self.assertEqual(meta["scope"], registry.SCOPE_PER_USER)
        self.assertEqual(meta["consumers"], ["brain-assist"])

    def test_freshrss_api_password_is_secret(self):
        self.assertTrue(registry.is_secret("freshrss", "api_password"))
        fake = "-".join(["fake", "api", "password"])
        masked = registry.mask("freshrss", {"api_password": fake})
        self.assertNotEqual(masked["api_password"], fake)

    def test_freshrss_required_fields(self):
        missing = registry.missing_required("freshrss", {})
        self.assertEqual(set(missing), {"Instance URL", "User", "API password"})


class TestProvidedByAndReuses(unittest.TestCase):
    """provided_by and reuses are optional class attributes to describe credential relationships."""

    def test_provided_by_home_assistant(self):
        meta = registry.CONNECTORS["home_assistant"]
        self.assertEqual(meta.get("provided_by"), "brain-assist")

    def test_provided_by_email(self):
        meta = registry.CONNECTORS["email"]
        self.assertEqual(meta.get("provided_by"), "brain-assist")

    def test_provided_by_radarr(self):
        meta = registry.CONNECTORS["radarr"]
        self.assertEqual(meta.get("provided_by"), "media-agent")

    def test_provided_by_immich(self):
        meta = registry.CONNECTORS["immich"]
        self.assertEqual(meta.get("provided_by"), "eri-brain-ingest")

    def test_reuses_caldav(self):
        meta = registry.CONNECTORS["caldav"]
        self.assertEqual(meta.get("reuses"), "nextcloud")

    def test_nextcloud_has_no_provided_by(self):
        meta = registry.CONNECTORS["nextcloud"]
        self.assertNotIn("provided_by", meta)


class TestEveryConnectorIsExplained(unittest.TestCase):
    """#381: a person who has not linked a connector reads, on its card, what
    linking it unlocks and where its documentation is."""

    def test_unlocks_and_docs(self):
        for key, meta in registry.CONNECTORS.items():
            unlocks = meta.get("unlocks", "")
            self.assertTrue(unlocks, f"{key}: missing `unlocks`")
            self.assertNotIn("\n", unlocks, key)
            self.assertLessEqual(len(unlocks), 120, key)
            self.assertTrue(str(meta.get("docs", "")).startswith("https://"), f"{key}: missing `docs`")


if __name__ == "__main__":
    unittest.main(verbosity=2)


# ── ingest sources declared by connectors ───────────────────────────────────

def test_ingest_sources_are_unique_ordered_and_well_formed():
    sources = registry.ingest_sources()
    ids = [s[0] for s in sources]
    assert len(ids) == len(set(ids))
    assert [s[2] for s in sources] == sorted(s[2] for s in sources)
    for sid, target, order, key in sources:
        assert target.count(":") == 1 and target.startswith("ingest_core.sources.")
        assert key in registry.CONNECTORS


def test_ask_terms_do_not_leak_into_the_catalog():
    assert "ask_terms" not in registry.CONNECTORS["wealthfolio"]
    assert "ingest_sources" not in registry.CONNECTORS["paperless"]


class TestWebdavConnector(unittest.TestCase):
    def test_it_is_a_per_user_documents_source_that_declares_its_ingest_source(self):
        c = registry.CONNECTORS["webdav"]
        self.assertEqual(c["category"], "documenti")
        self.assertEqual(c["scope"], registry.SCOPE_PER_USER)
        self.assertEqual(registry.missing_required("webdav", {}), ["WebDAV folder URL", "User", "Password"])
        self.assertTrue(registry.is_secret("webdav", "password"))
        self.assertIn("webdav", [sid for sid, _t, _o, _k in registry.ingest_sources()])
