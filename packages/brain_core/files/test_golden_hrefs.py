# SPDX-License-Identifier: MPL-2.0
"""Golden: the Nextcloud flavour hands out the SAME document ids as the ingest source has always stored.

`testdata/nextcloud_golden.json` is the list of hrefs the server sent (percent-encoding, `&amp;`, NFC/NFD accents,
emoji, parentheses, trailing slashes). `eri-brain-ingest/test_golden_nextcloud_doc_ids.py` pins the ingest to it;
this test pins the FileStore to it, byte for byte, so moving a consumer onto the store can never change an id (a
changed id re-embeds the whole index).
"""
import asyncio
import html
import json
from pathlib import Path
from urllib.parse import unquote

import httpx

from brain_core.files import NextcloudStore, WebDavStore

FX = json.loads((Path(__file__).parent / "testdata" / "nextcloud_golden.json").read_text(encoding="utf-8"))


def _server():
    entries = FX["entries"]

    def handle(req: httpx.Request) -> httpx.Response:
        assert req.method == "PROPFIND" and req.headers["depth"] in ("0", "1")
        cur = unquote(req.url.path).rstrip("/") + "/"
        blocks = []
        for e in entries:
            href = e["href"]
            plain = html.unescape(unquote(href))
            parent = plain.rstrip("/").rsplit("/", 1)[0] + "/"
            if plain != cur and parent != cur:
                continue
            body = "<d:resourcetype><d:collection/></d:resourcetype>" if e["dir"] else (
                "<d:resourcetype/><d:getcontentlength>700</d:getcontentlength>")
            blocks.append(f"<d:response><d:href>{href}</d:href><d:propstat><d:prop>{body}"
                          f"<d:getetag>&quot;{e['etag']}&quot;</d:getetag></d:prop></d:propstat></d:response>")
        return httpx.Response(207, content=("<d:multistatus xmlns:d=\"DAV:\">" + "".join(blocks)
                                            + "</d:multistatus>").encode())
    return httpx.MockTransport(handle)


def _walk(store):
    async def go():
        return [e async for e in store.walk("/")]
    return asyncio.run(go())


def test_nextcloud_doc_hrefs_are_the_raw_server_hrefs():
    t = _server()
    st = NextcloudStore("http://nextcloud.example", FX["account"], "pw",
                        client=lambda: httpx.AsyncClient(transport=t))
    files = sorted(e.doc_href for e in _walk(st) if not e.is_dir)
    assert files == sorted(e["href"] for e in FX["entries"] if not e["dir"])
    assert any("&amp;" in h for h in files) and any("cafe%CC%81" in h for h in files)   # the traps are in the fixture


def test_the_generic_flavour_hands_out_the_same_ids_for_the_same_server():
    t = _server()
    st = WebDavStore("http://nextcloud.example" + FX["base"], FX["account"], "pw",
                     client=lambda: httpx.AsyncClient(transport=t))
    files = sorted(e.doc_href for e in _walk(st) if not e.is_dir)
    assert files == sorted(e["href"] for e in FX["entries"] if not e["dir"])
