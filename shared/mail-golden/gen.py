#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Regenerate expected.json from the PYTHON ORACLE (brain-assist/assist/mailclient/unified.py). The Rust core must reproduce
expected.json over HTTP (see docs/dev/eri-mail-core-contract.md). Run from the repo root:

    cd brain-assist && python3 ../shared/mail-golden/gen.py [--check]

`--check` fails when the oracle no longer produces the committed file. Invented data only (dataset.json).
Normalisation (the harness for the Rust service applies the SAME rules to its answers before comparing):
  * every `cid` becomes `$cid:<n>` in order of first appearance across the whole run (ids are opaque and per-store keyed);
  * every `next_cursor` that is not null becomes `$cursor`; a request `cursor` of the form `$<step>` is the previous step's cursor;
  * a path segment `$cid:<step>:<subject>` is the cid of the item with that subject in that step's response;
  * the clock is FROZEN at 2026-12-02T00:00:00Z (the Rust harness must inject the same `now`);
  * `score` is rounded to 6 significant digits."""
import asyncio
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.getcwd(), os.path.join(os.getcwd(), "tests"), os.path.join(os.getcwd(), "..", "packages")]

import pytest  # noqa: E402,F401
from _mailworld import World, env_  # noqa: E402
from assist.mailclient import backend as B  # noqa: E402
from assist.mailclient import unified as U  # noqa: E402


class MP:
    """The two bits of `monkeypatch` the World uses."""
    def __init__(self):
        self.undo = []

    def setenv(self, k, v):
        os.environ[k] = v

    def setattr(self, obj, name, val):
        self.undo.append((obj, name, getattr(obj, name)))
        setattr(obj, name, val)


def build(ds, tmp):
    from pathlib import Path
    mp = MP()
    w = World(mp, Path(tmp), {p: [(m, ds["own"][m]) for m in mbs] for p, mbs in ds["persons"].items()})
    modes = ds.get("modes", {})              # mailbox id -> asked mode; the default is `index`, `live` is listed but not read
    if modes:
        w_mode = lambda box: (modes.get(box.id, "index"), None)  # noqa: E731
        mp.setattr(U.V, "mode_of", w_mode)
    for m in ds["messages"]:
        e = env_(m["id"], minutes=m["minutes"], subject=m["subject"], snippet=m.get("snippet", ""), seen=m.get("seen", True),
                 flagged=m.get("flagged", False), frm=m["from"], to=tuple(m.get("to", ["owner@example.test"])),
                 containers=tuple(m.get("containers", ["INBOX"])), irt=m.get("in_reply_to", ""), refs=m.get("references", []),
                 att=m.get("att", False), list_id=m.get("list_id", ""))
        w.st(m["person"], m["mailbox"]).upsert(e, tuple(m["verdict"]) if m.get("verdict") else None)
    return w


def q1(query, k, default=None):
    v = query.get(k, default)
    return v[0] if isinstance(v, list) else v


def call(person, req):
    p, q = req["path"], req.get("query") or {}
    flag = lambda k: str(q.get(k, "false")).lower() == "true"  # noqa: E731
    lst = lambda k: list(q.get(k, []))  # noqa: E731
    if p == "/v1/mail/inbox":
        if q.get("view") and q["view"] not in U.VIEWS:
            return 400, "mail.bad_view"
        if q.get("snoozed", "hide") not in U.SNOOZED:
            return 400, "mail.bad_snoozed"
        for d in ("after", "before"):
            if q.get(d) and (len(q[d]) != 10 or q[d][4] != "-"):
                return 400, "mail.bad_date"
        mine = {b.id for b in asyncio.run(U.V.boxes_of(person))}
        if any(a not in mine for a in lst("account")):
            return 404, "mail.mailbox"
        try:
            return 200, asyncio.run(U.list_inbox(person, accounts=lst("account"), container=(q.get("container", "INBOX") or None), labels=lst("label"),
                                                 unread=flag("unread"), starred=flag("starred"), has_att=flag("has_attachment"), after=q.get("after"),
                                                 before=q.get("before"), view=q.get("view"), snoozed=q.get("snoozed", "hide"), cursor=q.get("cursor"),
                                                 limit=int(q.get("limit", 50)), counts=flag("counts")))
        except B.MailError as e:
            return 400, e.code
    if p == "/v1/mail/inbox/counts":
        return 200, asyncio.run(U.counts_of(person, [], container=(q.get("container", "INBOX") or None)))
    if p == "/v1/mail/search":
        if q.get("sort", "relevance") not in ("relevance", "date"):
            return 400, "mail.bad_sort"
        if not q.get("q", "").strip():
            return 400, "mail.empty_query"
        return 200, asyncio.run(U.search(person, q["q"], accounts=lst("account"), sort=q.get("sort", "relevance"), cursor=q.get("cursor"),
                                         limit=int(q.get("limit", 25)), container=q.get("container")))
    if p.startswith("/v1/mail/conversations/"):
        _, _, _, _, mb, cid = p.split("/", 5)
        got = asyncio.run(U.conversation(person, mb, cid))
        return (200, got) if got else (404, "mail.not_found")
    if p == "/v1/mail/senders/categories":
        if req["method"] == "PUT":
            b = req["body"]
            return 200, {"mailboxes": asyncio.run(U.pin_sender(person, b["address"], b["category"]))}
        return 200, {"senders": asyncio.run(U.pinned_senders(person))}
    raise SystemExit("unknown path " + p)


NOW = 1796169600          # 2026-12-02T00:00:00Z: the fixtures' clock (relevance depends on the age of a message)


def main():
    import time
    time.time = lambda: float(NOW)
    cases = json.load(open(os.path.join(HERE, "cases.json")))
    ds = json.load(open(os.path.join(HERE, "dataset.json")))
    out = {"version": 1, "steps": []}
    with tempfile.TemporaryDirectory() as tmp:
        w = build(ds, tmp)
        raw: dict = {}                       # step -> raw response
        cidmap: dict = {}

        def norm(o, step):
            if isinstance(o, dict):
                r = {}
                for k, v in o.items():
                    if k == "cid":
                        r[k] = cidmap.setdefault(v, f"$cid:{len(cidmap) + 1}")
                    elif k == "next_cursor":
                        r[k] = "$cursor" if v else None
                    elif k == "score":
                        r[k] = float(f"{v:.6g}")
                    else:
                        r[k] = norm(v, step)
                return r
            if isinstance(o, list):
                return [norm(x, step) for x in o]
            return o
        for st in cases["steps"]:
            req = json.loads(json.dumps(st["request"]))
            q = req.get("query") or {}
            if q.get("cursor", "").startswith("$"):
                q["cursor"] = raw[q["cursor"][1:]]["next_cursor"]
                assert q["cursor"], f'{st["name"]}: the referenced step has no next_cursor (a case must not page past the end)'
            if "$cid:" in req["path"]:
                head, _, rest = req["path"].partition("$cid:")
                step, _, subj = rest.partition(":")
                it = next(i for i in raw[step]["items"] if i["subject"] == subj)
                req["path"] = head + it["cid"]
            status, body = call(st["person"], req)
            assert status == 200, (st["name"], status, body)
            raw[st["name"]] = body
            shown = json.loads(json.dumps(st["request"]))
            out["steps"].append({"name": st["name"], "note": st.get("note", ""), "person": st["person"], "request": shown,
                                 "response": {"status": status, "body": norm(body, st["name"])}})
        for er in cases["errors"]:
            out["steps"].append({"name": er["name"], "person": er["person"], "request": er["request"], "as": er.get("as"),
                                 "response": {"status": er["expect"]["status"], "error_code": er["expect"]["error_code"]}, "hand_written": True})
        # the oracle must really give the status of the hand-written ones it can reproduce
        for er in cases["errors"]:
            if er.get("as"):
                continue
            req = json.loads(json.dumps(er["request"]))
            q = req.get("query") or {}
            if q.get("cursor", "").startswith("$"):
                q["cursor"] = raw[q["cursor"][1:]]["next_cursor"]
            if "$cid:" in req["path"]:
                head, _, rest = req["path"].partition("$cid:")
                step, _, subj = rest.partition(":")
                req["path"] = head + next(i for i in raw[step]["items"] if i["subject"] == subj)["cid"]
            status, code = call(er["person"], req)
            assert (status, code) == (er["expect"]["status"], er["expect"]["error_code"]), (er["name"], status, code)
        w.close()
    text = json.dumps(out, indent=1, sort_keys=False) + "\n"
    path = os.path.join(HERE, "expected.json")
    if "--check" in sys.argv:
        assert open(path).read() == text, "expected.json differs from the oracle: regenerate"
        print("ok")
    else:
        open(path, "w").write(text)
        print("wrote", len(out["steps"]), "steps")


if __name__ == "__main__":
    main()
