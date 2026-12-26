# SPDX-License-Identifier: MPL-2.0
"""A small ERI Files server for brain-assist's tests, as an `httpx.MockTransport` handler.

It speaks the routes the notes provider uses (spaces, tree, item content, path content PUT with `If-Match` / `If-None-Match`, ops mkdir / move /
delete, changes) with the real server's shapes and refusals: a missing parent is 409 `parent_missing`, a stale `If-Match` is 412, a folder is deleted
only against the `dir_rev` just read (428 otherwise), the etag is `<content_rev>-<hash16>`, `changes` carries a head that moves on every commit and a
410 past the compaction floor. The bearer must be a session minted for the person (`session_for`). Invented names only.
"""
from __future__ import annotations

import hashlib
import json
import time
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qs, urlsplit

import httpx

BASE = "http://files.example:8795"


class Node:
    def __init__(self, uid: str, name: str, is_dir: bool, parent: Optional["Node"], data: bytes = b""):
        self.uid, self.name, self.is_dir, self.parent, self.data = uid, name, is_dir, parent, data
        self.kids: Dict[str, "Node"] = {}
        self.rev, self.dir_rev, self.mtime = 1, 1, int(time.time())

    @property
    def etag(self) -> str:
        return f"d{self.dir_rev}" if self.is_dir else f"{self.rev}-{hashlib.sha256(self.data).hexdigest()[:16]}"

    def item(self) -> Dict[str, Any]:
        return {"id": self.uid, "name": self.name, "is_dir": self.is_dir, "size": len(self.data), "mtime": self.mtime,
                "etag": self.etag, "hash": None if self.is_dir else hashlib.sha256(self.data).hexdigest(),
                "dir_rev": self.dir_rev if self.is_dir else None, "parent": self.parent.uid if self.parent else None}


class FakeFiles:
    def __init__(self, spaces: Optional[Dict[str, str]] = None, tokens: Optional[Dict[str, str]] = None):
        """`spaces`: space name -> owner scope. `tokens`: bearer -> person (every bearer is accepted when empty)."""
        self.n = 0
        self.head = 0
        self.floor = 0
        self.spaces: Dict[str, Node] = {}
        self.owner: Dict[str, str] = dict(spaces or {})
        self.tokens = tokens or {}
        for name in self.owner:
            self.spaces[name] = Node(self._uid(), "", True, None)
        self.by_uid: Dict[str, Node] = {}
        self.log: List[tuple] = []
        self.changes_log: List[dict] = []
        self.fail_next: List[httpx.Response] = []
        self.members: Dict[str, Dict[str, str]] = {}       # item uid -> {member scope: role}
        for r in self.spaces.values():
            self.by_uid[r.uid] = r

    def _uid(self) -> str:
        self.n += 1
        return f"{self.n:032x}"

    # -- direct access for the tests ------------------------------------------------------
    def node(self, space: str, path: str) -> Optional[Node]:
        cur = self.spaces[space]
        for seg in [s for s in path.split("/") if s]:
            cur = cur.kids.get(seg.casefold())  # type: ignore[assignment]
            if cur is None:
                return None
        return cur

    def write(self, space: str, path: str, data: bytes) -> Node:
        """An out-of-band commit (another device): creates parents, bumps the head."""
        parts = [s for s in path.split("/") if s]
        cur = self.spaces[space]
        for seg in parts[:-1]:
            nxt = cur.kids.get(seg.casefold())
            if nxt is None:
                nxt = self._add(cur, seg, True)
            cur = nxt
        return self._put(cur, parts[-1], data)

    def remove(self, space: str, path: str) -> None:
        n = self.node(space, path)
        assert n is not None and n.parent is not None
        self._detach(n)

    def tree_files(self, space: str) -> Dict[str, bytes]:
        out: Dict[str, bytes] = {}

        def walk(n: Node, pre: str) -> None:
            for k in n.kids.values():
                if k.is_dir:
                    walk(k, f"{pre}{k.name}/")
                else:
                    out[f"{pre}{k.name}"] = k.data
        walk(self.spaces[space], "")
        return out

    def _root_of(self, n: Node) -> Node:
        while n.parent is not None:
            n = n.parent
        return n

    def _granted(self, n: Node, person: str) -> bool:
        cur: Optional[Node] = n
        while cur is not None:
            if person in self.members.get(cur.uid, {}):
                return True
            cur = cur.parent
        return False

    # -- mutation core --------------------------------------------------------------------
    def _bump(self, op: str, n: Node) -> None:
        self.head += 1
        self.changes_log.append({"seq": self.head, "op": op, "id": n.uid})
        p = n.parent
        while p is not None:
            p.dir_rev = self.head
            p = p.parent

    def _add(self, parent: Node, name: str, is_dir: bool, data: bytes = b"") -> Node:
        n = Node(self._uid(), name, is_dir, parent, data)
        parent.kids[name.casefold()] = n
        self.by_uid[n.uid] = n
        self._bump("create", n)
        return n

    def _put(self, parent: Node, name: str, data: bytes) -> Node:
        cur = parent.kids.get(name.casefold())
        if cur is None:
            return self._add(parent, name, False, data)
        if cur.data != data:
            cur.data, cur.rev, cur.mtime = data, cur.rev + 1, int(time.time())
            self._bump("update", cur)
        return cur

    def _detach(self, n: Node) -> None:
        assert n.parent is not None
        del n.parent.kids[n.name.casefold()]
        self._bump("delete", n)

    # -- the HTTP face --------------------------------------------------------------------
    def _err(self, status: int, code: str, **extra: Any) -> httpx.Response:
        return httpx.Response(status, json={"error": {"code": code, "message": code}, **extra})

    def _lookup(self, space: str, rel: str) -> Optional[Node]:
        return self.node(space, rel)

    def handle(self, req: httpx.Request) -> httpx.Response:
        u = urlsplit(str(req.url))
        path, m, q = u.path, req.method, {k: v[0] for k, v in parse_qs(u.query).items()}
        self.log.append((m, path, q))
        if self.fail_next:
            return self.fail_next.pop(0)
        auth = req.headers.get("authorization", "")
        person = self.tokens.get(auth.removeprefix("Bearer ")) if self.tokens else "*"
        if person is None:
            return self._err(401, "unauthorized")
        if path == "/v1/files/spaces":
            return httpx.Response(200, json={"spaces": [
                {"name": n, "kind": "personal", "scope": s, "role": "owner", "root": self.spaces[n].uid}
                for n, s in self.owner.items() if person in ("*", s)]})
        if path == "/v1/files/shared" and m == "GET":
            with_me = []
            for space, root in self.spaces.items():
                for uid, grants in self.members.items():
                    n = self.by_uid.get(uid)
                    if n is not None and person in grants and self._root_of(n) is root:
                        with_me.append({"kind": "folder" if n.is_dir else "file", "space": space, "item": uid, "name": n.name,
                                        "role": grants[person], "owner": self.owner[space]})
            return httpx.Response(200, json={"with_me": with_me, "by_me": []})
        parts = path.split("/")
        if len(parts) >= 7 and parts[4] == "items" and parts[5:7] and parts[3] in self.spaces and person not in ("*", self.owner[parts[3]]):
            n = self.by_uid.get(parts[5])                       # somebody else's space: only what a grant on the item or an ancestor reaches
            if n is None or parts[6] != "content" or m != "GET" or not self._granted(n, person):
                return self._err(404, "not_found")
            return httpx.Response(200, content=n.data)
        if len(parts) < 5 or parts[1:3] != ["v1", "files"] or parts[3] not in self.spaces:
            return self._err(404, "not_found")
        space, what = parts[3], "/".join(parts[4:])
        if person not in ("*", self.owner[space]):
            return self._err(404, "not_found")
        if what == "tree" and m == "GET":
            d = self.by_uid.get(q.get("parent", ""))
            if d is None or not d.is_dir:
                return self._err(404, "not_found")
            kids = sorted(d.kids.values(), key=lambda k: k.name)
            after = q.get("after")
            if after:
                kids = [k for k in kids if k.name > after]
            lim = int(q.get("limit", 500))
            page = kids[:lim]
            return httpx.Response(200, json={"parent": d.uid, "etag": d.etag, "items": [k.item() for k in page],
                                             "next": page[-1].name if len(kids) > lim else None})
        if what.startswith("items/") and "/members" in what:
            uid, _, member = what.split("/", 1)[1].partition("/members")
            uid, member = uid.strip("/"), member.strip("/")
            n = self.by_uid.get(uid)
            if n is None or n.parent is None:
                return self._err(404, "not_found")
            g = self.members.setdefault(uid, {})
            if m == "GET":
                return httpx.Response(200, json={"owner": self.owner[space], "item": uid, "inherited": [],
                                                 "members": [{"member": k, "role": v, "granted_by": person, "ts": 0} for k, v in g.items()]})
            if m == "PUT":
                role = json.loads(req.content).get("role")
                if role not in ("read", "write", "admin") or (role == "admin" and not n.is_dir):
                    return self._err(400, "bad_request")
                g[member] = role
                return httpx.Response(200, json={"member": member, "role": role})
            if m == "DELETE":
                return httpx.Response(204) if g.pop(member, None) else self._err(404, "not_found")
        if what.startswith("items/") and what.endswith("/content") and m == "GET":
            n = self.by_uid.get(what.split("/")[1])
            if n is None or n.is_dir:
                return self._err(404, "not_found")
            return httpx.Response(200, content=n.data)
        if what == "content" and m == "PUT":
            rel = q.get("path", "")
            segs = [s for s in rel.split("/") if s]
            parent = self.spaces[space]
            for seg in segs[:-1]:
                parent = parent.kids.get(seg.casefold())  # type: ignore[assignment]
                if parent is None or not parent.is_dir:
                    return self._err(409, "parent_missing")
            cur = parent.kids.get(segs[-1].casefold())
            im, inm = req.headers.get("if-match"), req.headers.get("if-none-match")
            if inm == "*" and cur is not None:
                return self._err(412, "precondition_failed")
            if im and (cur is None or cur.etag != im.strip('"')):
                return self._err(412, "precondition_failed")
            return httpx.Response(200, json=self._put(parent, segs[-1], req.content).item())
        if what == "ops" and m == "POST":
            out = []
            for o in json.loads(req.content).get("ops", []):
                out.append(self._op(space, o))
            return httpx.Response(200, json={"results": out})
        if what == "changes" and m == "GET":
            cur = q.get("cursor")
            if cur:
                epoch, _, seq = cur.partition(".")
                if int(seq) < self.floor:
                    return httpx.Response(410, json={"error": {"code": "resync"}, "epoch": 1, "head": self.head, "cursor": f"1.{self.head}"})
                rows = [c for c in self.changes_log if c["seq"] > int(seq)]
            else:
                rows = list(self.changes_log)
            lim = int(q.get("limit", 500))
            page = rows[:lim]
            last = page[-1]["seq"] if page else (int(cur.split(".")[1]) if cur else 0)
            return httpx.Response(200, json={"epoch": 1, "cursor": f"1.{last}", "head": self.head, "more": last < self.head, "changes": page})
        return self._err(404, "not_found")

    def _op(self, space: str, o: Dict[str, Any]) -> Dict[str, Any]:
        def fail(status: int, code: str) -> Dict[str, Any]:
            return {"ok": False, "status": status, "error": {"code": code, "message": code}}
        op = o.get("op")
        if op == "mkdir":
            segs = [s for s in o["path"].split("/") if s]
            parent = self.spaces[space]
            for seg in segs[:-1]:
                parent = parent.kids.get(seg.casefold())  # type: ignore[assignment]
                if parent is None:
                    return fail(409, "parent_missing")
            if segs[-1].casefold() in parent.kids:
                return fail(409, "exists")
            return {"ok": True, "item": self._add(parent, segs[-1], True).item()}
        if op == "delete":
            n = self.node(space, o["path"])
            if n is None or n.parent is None:
                return fail(404, "not_found")
            if n.is_dir and o.get("base_dir_rev") != n.dir_rev:
                return fail(428 if "base_dir_rev" not in o else 412, "dir_rev_required")
            self._detach(n)
            return {"ok": True, "item": n.item()}
        if op == "move":
            n = self.node(space, o["from"])
            if n is None or n.parent is None:
                return fail(404, "not_found")
            segs = [s for s in o["to"].split("/") if s]
            parent = self.spaces[space]
            for seg in segs[:-1]:
                parent = parent.kids.get(seg.casefold())  # type: ignore[assignment]
                if parent is None:
                    return fail(409, "parent_missing")
            if segs[-1].casefold() in parent.kids and not o.get("replace"):
                return fail(409, "exists")
            del n.parent.kids[n.name.casefold()]
            n.parent, n.name = parent, segs[-1]
            parent.kids[n.name.casefold()] = n
            self._bump("move", n)
            return {"ok": True, "item": n.item()}
        return fail(400, "bad_request")

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)
