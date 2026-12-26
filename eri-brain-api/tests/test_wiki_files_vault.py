# SPDX-License-Identifier: MPL-2.0
"""FilesVault (SPEC 1001, W1) against a small fake of the Files API on httpx.MockTransport."""
from __future__ import annotations

import json
import uuid

import httpx
import pytest

from wikilib.files_vault import FilesClient, FilesVault
from wikilib.vault import VaultError


class FakeFiles:
    def __init__(self):
        self.files = {}            # path -> bytes
        self.dirs = {""}

    def _tree(self, parent_path):
        pre = parent_path + "/" if parent_path else ""
        items, seen = [], set()
        for d in sorted(self.dirs):
            if d and d.startswith(pre) and "/" not in d[len(pre):]:
                items.append({"id": "d:" + d, "name": d[len(pre):], "is_dir": True})
        for f in sorted(self.files):
            if f.startswith(pre) and "/" not in f[len(pre):]:
                items.append({"id": "f:" + f, "name": f[len(pre):], "is_dir": False})
        return items

    def handler(self, req: httpx.Request) -> httpx.Response:
        path = req.url.path.split("/", 4)[4]
        q = dict(req.url.params)
        if path == "content" and req.method == "GET":
            f = self.files.get(q["path"])
            return httpx.Response(404) if f is None else httpx.Response(200, content=f, headers={"etag": f'"{len(f)}-{hash(f)}"'})
        if path == "content" and req.method == "PUT":
            assert "/".join(q["path"].split("/")[:-1]) in self.dirs, "parent folders are made first"
            self.files[q["path"]] = req.content
            return httpx.Response(200, headers={"etag": f'"{len(req.content)}-{hash(req.content)}"'})
        if path == "ops":
            for o in json.loads(req.content)["ops"]:
                if o["op"] == "mkdir":
                    self.dirs.add(o["path"])
                elif o["op"] == "delete":
                    if o["path"] not in self.files:
                        return httpx.Response(404)
                    del self.files[o["path"]]
                elif o["op"] == "move":
                    self.files[o["to"]] = self.files.pop(o["from"])
            return httpx.Response(200, json={})
        if path == "tree":
            parent = q.get("parent")
            return httpx.Response(200, json={"items": self._tree(parent[2:] if parent else "")})
        return httpx.Response(404)


@pytest.fixture
def vault():
    fake = FakeFiles()
    c = FilesClient("http://files.example.org", "tok", "wiki", transport=httpx.MockTransport(fake.handler))
    return FilesVault(c), fake


def test_roundtrip_move_delete_listing(vault):
    v, fake = vault
    v.write("personal--alice/home/a/b.md", "hello")
    assert fake.files == {"home/a/b.md": b"hello"}          # the space dir is not part of the Files path
    assert v.read("personal--alice/home/a/b.md")[0] == "hello"
    assert v.read("personal--alice/home/none.md") is None
    v.write_bytes("personal--alice/home/_assets/x.png", b"\x89PNG")
    assert v.listing("personal--alice/home") == ["personal--alice/home/_assets/x.png", "personal--alice/home/a/b.md"]
    v.move("personal--alice/home/a/b.md", "personal--alice/home/c/d.md")
    assert "home/c/d.md" in fake.files and "home/a/b.md" not in fake.files
    with pytest.raises(VaultError) as e:
        v.move("personal--alice/home/nope.md", "personal--alice/home/z.md")
    assert e.value.status == 404
    assert v.delete("personal--alice/home/c/d.md") is True and v.delete("personal--alice/home/c/d.md") is False
    assert v.count() == 1


def test_paths_and_sizes_are_still_validated(vault):
    v, _ = vault
    for bad in ("personal--alice/../x.md", "/abs.md", "only-one-part"):
        with pytest.raises(VaultError):
            v.write(bad, "x")
    with pytest.raises(VaultError) as e:
        v.write("personal--alice/home/big.md", "x" * (512 * 1024 + 1))
    assert e.value.status == 413
