# SPDX-License-Identifier: MPL-2.0
"""The ingest's PROPFIND parser against the REAL ERI Files compat root (when `ERI_FILES_BIN` is set).

The first bridge would have found 4 documents out of thousands because the parser depended on how the
other server happened to serialise its XML. This pins the other direction: whatever the Rust server
sends for the Nextcloud-shaped root must be read completely by `propfind_entries`, hrefs byte for byte.
"""
from __future__ import annotations

import html
import json
import os
import socket
import subprocess
import time
from urllib.parse import unquote

import httpx
import pytest

from test_support import ING

PROPFIND = (b'<?xml version="1.0"?><d:propfind xmlns:d="DAV:" xmlns:nc="http://nextcloud.org/ns"><d:prop>'
            b'<d:getetag/><d:resourcetype/><d:getlastmodified/><nc:system-tags/></d:prop></d:propfind>')
NAMES = ["plain.txt", "Tom & Jerry (final).pdf", "café à la plage.md", "100% sure + more #1.txt",
         "it's.txt", "Notes x:y@z.txt"]


@pytest.fixture()
def server(tmp_path):
    exe = os.environ.get("ERI_FILES_BIN")
    if not exe or not os.path.exists(exe):
        pytest.skip("ERI_FILES_BIN is not set")
    vol = tmp_path / "vol"
    vol.mkdir()
    compat = tmp_path / "compat.json"
    compat.write_text(json.dumps({"aliases": {"alice": "personal-alice"}}))
    env = {**os.environ, "ERI_FILES_VOLUMES": f"main={vol}", "ERI_FILES_SCAN_INTERVAL": "0",
           "ERI_FILES_RESERVE_MB": "0", "ERI_FILES_COMPAT_FILE": str(compat)}
    subprocess.run([exe, "space-add", "--name", "personal-alice", "--scope", "alice"], env=env, check=True,
                   stdout=subprocess.DEVNULL)
    token = subprocess.run([exe, "device-add", "--name", "t", "--scope", "alice"], env=env, check=True,
                           capture_output=True, text=True).stdout.strip()
    with socket.socket() as sk:
        sk.bind(("127.0.0.1", 0))
        port = sk.getsockname()[1]
    proc = subprocess.Popen([exe, "serve"], env={**env, "ERI_FILES_LISTEN": f"127.0.0.1:{port}"},
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(100):
        try:
            socket.create_connection(("127.0.0.1", port), 0.2).close()
            break
        except OSError:
            time.sleep(0.1)
    yield f"http://127.0.0.1:{port}", token
    proc.terminate()
    proc.wait(timeout=10)


def test_every_document_of_the_compat_root_is_read_by_the_ingest_parser(server):
    base, token = server
    auth = ("u", token)
    root = f"{base}/remote.php/dav/files/alice"
    with httpx.Client(auth=auth) as c:
        for n in NAMES:
            r = c.put(f"{root}/{httpx.URL('/').join(n.replace('%', '%25').replace('#', '%23').replace('?', '%3F'))}",
                      content=b"x" * 600)
            assert r.status_code in (201, 204), (n, r.status_code, r.text[:200])
        assert c.request("MKCOL", f"{root}/Sub").status_code == 201
        assert c.put(f"{root}/Sub/inner.txt", content=b"y" * 600).status_code in (201, 204)
        r = c.request("PROPFIND", f"{root}/", headers={"Depth": "1", "Content-Type": "application/xml"}, content=PROPFIND)
        assert r.status_code == 207
        top = ING.propfind_entries(r.text)
        r2 = c.request("PROPFIND", f"{root}/Sub/", headers={"Depth": "1", "Content-Type": "application/xml"}, content=PROPFIND)
        sub = ING.propfind_entries(r2.text)
    files = [e for e in top if not e["is_dir"]]
    # the root, the folder and every file: nothing silently missing
    assert len(files) == len(NAMES), [e["href"] for e in top]
    assert any(e["is_dir"] for e in top)
    assert {unquote(html.unescape(e["href"])).rsplit("/", 1)[-1] for e in files} == set(NAMES)
    assert all(e["href"].startswith("/remote.php/dav/files/alice/") for e in files)
    assert all(e["etag"] and e["lastmodified"] for e in files)
    assert len([e for e in sub if not e["is_dir"]]) == 1
    # the trap of the doc_id: the href is the key of the index, so the characters the real server
    # percent-encodes (`&` as %26, `'` as %27, `#`, `+`, `%`) must come back encoded, not decoded
    assert any("%26" in e["href"] for e in files) and any("%27" in e["href"] for e in files)
