# SPDX-License-Identifier: MPL-2.0
"""Fixes from the 2026-10-23 code review of the ingest (offline, no network).

    cd eri-brain-ingest && python -m pytest test_review_fixes.py -q

* TLS is verified by default (Paperless, Nextcloud, HiNotes), with
  INGEST_TLS_VERIFY=0 or a CA bundle path as explicit options;
* the Nextcloud URL keeps its scheme (it was forced from https to http);
* WebDAV hrefs pointing to another origin are not followed (they would get
  the Nextcloud Basic credentials);
* a RAG delete reaches doc_ids with slashes (Nextcloud's are hrefs);
* an owner change purges the previous owner's distilled facts BEFORE the RAG
  copy, so a failed purge is retried at the next cycle;
"""
from __future__ import annotations

import os
import unittest
from tempfile import TemporaryDirectory

from test_support import _FakeResponse, _FakeWebDAV, _repoint, _run, load_ingest, service_source


class _RecordingDAV(_FakeWebDAV):
    """_FakeWebDAV that remembers how the client was built."""

    def __init__(self, tree, extra_blocks=""):
        super().__init__(tree)
        self.client_kwargs: list = []
        self.extra_blocks = extra_blocks

    def AsyncClient(self, *a, **k):
        self.client_kwargs.append(k)
        return self

    async def request(self, method, url, headers=None, content=None):
        r = await super().request(method, url, headers=headers, content=content)
        if self.extra_blocks and len(self.propfinds) == 1:
            r = _FakeResponse(r.text.replace("</d:multistatus>", self.extra_blocks + "</d:multistatus>"))
        return r


def _nc_module(tmp, **env):
    mod = load_ingest(**env)
    _repoint(mod, tmp)
    return mod


def _wire_nc(mod, dav, downloads):
    async def _download(client, url, suffix):
        downloads.append(url)
        return "", 0, "", 404

    async def _known(source, only_user=""):
        return {}

    async def _noop(*a, **k):
        return None

    mod.httpx = dav
    mod._download_to_temp = _download
    mod.rag_fetch_known = _known
    mod.enqueue_weekly_distill = _noop


CFG = {"url": "https://nc.example.test", "user": "acct", "password": "pw", "path": "/"}
BASE = "/remote.php/dav/files/acct"


class TestTlsAndScheme(unittest.TestCase):

    def _cycle(self, **env):
        with TemporaryDirectory() as tmp:
            mod = _nc_module(tmp, **env)
            dav = _RecordingDAV({f"{BASE}/": "d", f"{BASE}/a.md": "e1"})
            downloads: list = []
            _wire_nc(mod, dav, downloads)
            _run(mod._ingest_nextcloud_one("acct", dict(CFG)))
            return dav, downloads

    def test_nextcloud_keeps_https_and_verifies_tls_by_default(self):
        dav, downloads = self._cycle()
        self.assertTrue(dav.propfinds and dav.propfinds[0].startswith("https://nc.example.test/"),
                        dav.propfinds)
        self.assertTrue(downloads and downloads[0].startswith("https://nc.example.test/"), downloads)
        self.assertIs(dav.client_kwargs[0].get("verify", True), True)

    def test_tls_verify_can_be_disabled_or_pointed_to_a_ca(self):
        dav, _ = self._cycle(INGEST_TLS_VERIFY="0")
        self.assertIs(dav.client_kwargs[0].get("verify"), False)
        dav, _ = self._cycle(INGEST_TLS_VERIFY="/etc/ssl/private-ca.pem")
        self.assertEqual(dav.client_kwargs[0].get("verify"), "/etc/ssl/private-ca.pem")

    def test_no_connector_disables_verification_in_the_source(self):
        src = service_source()
        self.assertNotIn("verify=False", src)
        self.assertNotIn('replace("https://", "http://")', src)


class TestForeignHrefs(unittest.TestCase):

    def test_absolute_href_to_another_host_is_not_followed(self):
        evil = ("<d:response><d:href>http://attacker.example.test/remote.php/dav/files/acct/x/</d:href>"
                "<d:propstat><d:prop><d:getetag>&quot;d&quot;</d:getetag>"
                "<d:resourcetype><d:collection/></d:resourcetype></d:prop></d:propstat></d:response>"
                "<d:response><d:href>http://attacker.example.test/steal.md</d:href>"
                "<d:propstat><d:prop><d:getetag>&quot;e9&quot;</d:getetag></d:prop></d:propstat></d:response>")
        with TemporaryDirectory() as tmp:
            mod = _nc_module(tmp)
            dav = _RecordingDAV({f"{BASE}/": "d", f"{BASE}/a.md": "e1"}, extra_blocks=evil)
            downloads: list = []
            _wire_nc(mod, dav, downloads)
            _run(mod._ingest_nextcloud_one("acct", dict(CFG)))
        touched = dav.propfinds + downloads
        self.assertFalse([u for u in touched if "attacker" in u], touched)
        self.assertTrue([u for u in downloads if u.endswith("/a.md")], downloads)


class _Client:
    def __init__(self, seen, fail_on=()):
        self.seen, self.fail_on = seen, fail_on

    def __call__(self, *a, **k):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *e):
        return False

    def _resp(self, url):
        seen, fail = self.seen, any(f in url for f in self.fail_on)

        class R:
            def raise_for_status(self):
                if fail:
                    raise RuntimeError("HTTP 503")

            def json(self):
                return {"deleted": 1}
        seen.append(url)
        return R()

    async def delete(self, url, params=None):
        return self._resp(url)

    async def post(self, url, json=None):
        return self._resp(url)


class TestRagDeleteAndEviction(unittest.TestCase):

    def test_rag_delete_encodes_the_doc_id(self):
        mod = load_ingest()
        seen: list = []

        class H:
            AsyncClient = _Client(seen)
        mod.httpx = H
        n = _run(mod.rag_delete(f"{BASE}/Docs/a b?.pdf", "nextcloud", "acct"))
        self.assertEqual(n, 1)
        self.assertTrue(seen[0].endswith("/v1/source/%2Fremote.php%2Fdav%2Ffiles%2Facct%2FDocs%2Fa%20b%3F.pdf"),
                        seen[0])

    def test_failed_purge_keeps_the_rag_copy_so_the_next_cycle_retries(self):
        mod = load_ingest()
        seen: list = []

        class H:
            AsyncClient = _Client(seen, fail_on=("/distilled/purge",))
        mod.httpx = H
        mod.delete_markdown = lambda *a, **k: None
        _run(mod.evict_if_owner_changed({"d": {"old": "h"}}, "d", "new", "paperless"))
        self.assertTrue([u for u in seen if "/distilled/purge" in u])
        self.assertFalse([u for u in seen if "/v1/source/" in u],
                         "RAG copy removed although the distilled facts were not")

    def test_successful_purge_then_rag_delete(self):
        mod = load_ingest()
        seen: list = []

        class H:
            AsyncClient = _Client(seen)
        mod.httpx = H
        mod.delete_markdown = lambda *a, **k: None
        _run(mod.evict_if_owner_changed({"d": {"old": "h"}}, "d", "new", "paperless"))
        kinds = ["purge" if "/distilled/purge" in u else "rag" for u in seen]
        self.assertEqual(kinds, ["purge", "rag"])


if __name__ == "__main__":
    unittest.main()
