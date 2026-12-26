# SPDX-License-Identifier: MPL-2.0
"""The filing executor, its move log and undo (SPEC §999.6) against an in-memory ERI Files with the real semantics that matter: moves by
item uid, `op_id` idempotency, create-only uploads, a trash, a lost answer. Failure is injected at every step of a cross-space copy.
Invented names only."""
import asyncio
import hashlib
import os
import re
import pathlib

import pytest

from assist import files_session
from assist.files_port import FilesError
from assist.filing import decide as D, executor as X, log as L, store as S

BILLS, TAXES, INBOX = "d-bills", "d-taxes", "d-inbox"


class FakeFiles:
    def __init__(self):
        self.items = {"houses": {}, "family": {}}
        self.roots = {"houses": "root-h", "family": "root-f"}
        self.n = 0
        self.ops_done = {}
        self.trash = {}
        self.calls = []
        self.fail = {}              # method name -> FilesError code (raised once, then cleared)
        self.lose_answer = False    # the next ops call APPLIES and then raises (the answer is lost)
        for sp, root in self.roots.items():
            self.items[sp][root] = {"id": root, "name": "", "parent": None, "is_dir": True, "hash": None, "size": 0}
        self.mkdir("houses", "d-bills", "Bills", "root-h")
        self.mkdir("houses", "d-taxes", "Taxes", "root-h")
        self.mkdir("houses", "d-inbox", "To sort", "root-h")
        self.mkdir("family", "f-docs", "Docs", "root-f")

    def mkdir(self, sp, uid, name, parent):
        self.items[sp][uid] = {"id": uid, "name": name, "parent": parent, "is_dir": True, "hash": None, "size": 0}

    def add(self, sp, parent, name, data=b"x", uid=None):
        self.n += 1
        uid = uid or f"u{self.n}"
        self.items[sp][uid] = {"id": uid, "name": name, "parent": parent, "is_dir": False, "hash": hashlib.sha256(data).hexdigest(), "size": len(data), "data": data}
        return uid

    def path(self, sp, uid):
        parts = []
        while uid and self.items[sp][uid]["parent"]:
            parts.append(self.items[sp][uid]["name"])
            uid = self.items[sp][uid]["parent"]
        return "/".join(reversed(parts))

    def view(self, sp, uid):
        it = self.items[sp].get(uid)
        if it is None or it.get("deleted"):
            return None
        return {k: v for k, v in it.items() if k not in ("data", "deleted")} | {"path": self.path(sp, uid)}

    def _boom(self, name):
        code = self.fail.pop(name, None)
        if code:
            raise FilesError(code)

    async def item(self, space, uid):
        self.calls.append(("item", space, uid))
        self._boom("item")
        return self.view(space, uid)

    async def children(self, space, parent, after=None):
        return {"items": [self.view(space, u) for u, it in self.items[space].items() if it["parent"] == parent and not it.get("deleted")], "next": None}

    def find(self, sp, path):
        for u, it in self.items[sp].items():
            if not it.get("deleted") and self.path(sp, u) == path:
                return u
        return None

    async def ops(self, space, ops):
        self.calls.append(("ops", space, [o["op"] for o in ops]))
        self._boom("ops")
        out = []
        for o in ops:
            if o["op_id"] in self.ops_done:
                out.append(self.ops_done[o["op_id"]])
                continue
            uid = self.find(space, o.get("from") or o.get("path"))
            if o.get("expected_item") and uid != o["expected_item"]:
                out.append({"ok": False, "status": 412})
                continue
            if o["op"] == "move":
                dest_parent = self.find(space, "/".join(o["to"].split("/")[:-1])) or self.roots[space]
                self.items[space][uid]["parent"] = dest_parent
                self.items[space][uid]["name"] = o["to"].split("/")[-1]
            elif o["op"] == "delete":
                self.items[space][uid]["deleted"] = True
                self.trash[(space, len(self.trash) + 1)] = {"id": len(self.trash) + 1, "path": o["path"], "uid": uid}
            res = {"ok": True, "item": {"id": uid}}
            self.ops_done[o["op_id"]] = res
            out.append(res)
        if self.lose_answer:
            self.lose_answer = False
            raise FilesError("files_unreachable")
        return out

    async def ops_lookup(self, space, op_id):
        return self.ops_done.get(op_id)

    async def download(self, space, uid):
        self._boom("download")
        return self.items[space][uid]["data"]

    async def put(self, space, folder, name, data, op_id, if_match=None):
        self.calls.append(("put", space, folder, name))
        self._boom("put")
        if any(it["parent"] == folder and it["name"] == name and not it.get("deleted") for it in self.items[space].values()):
            raise FilesError("files_conflict")
        uid = self.add(space, folder, name, data)
        return {"id": uid, "hash": self.items[space][uid]["hash"]}

    async def trash_list(self, space):
        return [{"id": t["id"], "path": t["path"]} for (sp, _), t in self.trash.items() if sp == space]

    async def trash_restore(self, space, trash_id):
        self.calls.append(("restore", space, trash_id))
        t = next(t for (sp, _), t in self.trash.items() if sp == space and t["id"] == trash_id)
        self.items[space][t["uid"]].pop("deleted", None)


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setattr(L.FilingLog, "_key", lambda self: b"k" * 32)
    monkeypatch.setenv("FILING_MODE", "live")
    ff = FakeFiles()
    log = L.FilingLog(str(tmp_path))
    ex = X.Executor(ff, log, "alice", now=lambda: 1_800_000_000.0, inbox_of=lambda sp: INBOX if sp == "houses" else None)
    return ff, log, ex


def dec(space="houses", uid=BILLS, kind="ask", mode="ask", must=(), evidence=("rule:r1",), conf=0.95):
    f = D.Folder(space, uid, ("Bills",), "bucket")
    return D.Decision(kind, f, conf, list(evidence), "reason", [], mode, list(must), [])


def it(uid, name="Gas bill.pdf", space="houses", **kw):
    return D.Item(source="inbox", name=name, space_from=space, uid=uid, sender="billing@energy.example.org", doc_type="invoice", **kw)


def run(c):
    return asyncio.run(c)


# ── inside a space ──────────────────────────────────────────────────────────

def test_a_move_is_by_uid_logged_before_and_settled_after(world):
    ff, log, ex = world
    u = ff.add("houses", INBOX, "Gas bill.pdf", b"gas")
    r = run(ex.file_item(dec(), it(u), approved=True))
    assert r.ok and r.code == "done"
    assert ff.items["houses"][u]["parent"] == BILLS and ff.items["houses"][u]["name"] == "Gas bill.pdf"
    row = log.get(r.log_id)
    assert row["state"] == "done" and row["kind"] == "move" and row["parent_from_uid"] == INBOX and row["parent_to_uid"] == BILLS and row["decided_by"] == "person"
    assert row["evidence"] == ["rule:r1"] and len(row["op_ids"]) == 1
    blob = pathlib.Path(log.path).read_bytes()
    assert b"Gas bill" not in blob, "no name in clear in the log"


def test_a_taken_name_becomes_name_2_and_an_identical_file_is_not_moved(world):
    ff, log, ex = world
    ff.add("houses", BILLS, "Gas bill.pdf", b"different")
    u = ff.add("houses", INBOX, "Gas bill.pdf", b"gas")
    r = run(ex.file_item(dec(), it(u), approved=True))
    assert r.ok and ff.items["houses"][u]["name"] == "Gas bill (2).pdf"
    ff.add("houses", BILLS, "Same.pdf", b"same bytes")
    d = ff.add("houses", INBOX, "Copy of same.pdf", b"same bytes")
    r2 = run(ex.file_item(dec(), it(d, "Copy of same.pdf"), approved=True))
    assert not r2.ok and r2.code == "duplicate" and ff.items["houses"][d]["parent"] == INBOX, "«it is already there»: the item stays"
    assert X.unique_name("a.pdf", ["A.PDF", "a (2).pdf"]) == "a (3).pdf" and X.unique_name("noext", ["noext"]) == "noext (2)" and X.unique_name(".hid", [".hid"]) == ".hid (2)"


def test_a_retry_is_the_same_operation_and_a_lost_answer_is_settled_by_asking_files(world):
    ff, log, ex = world
    u = ff.add("houses", INBOX, "Lost.pdf", b"l")
    ff.lose_answer = True
    r = run(ex.file_item(dec(), it(u, "Lost.pdf"), approved=True))
    assert r.ok and r.code == "done", "the answer was lost but the op was applied: Files said so when asked"
    assert sum(1 for c in ff.calls if c[0] == "ops") == 1
    ff.ops_done.clear()
    ff.items["houses"][u]["parent"] = INBOX
    ff.lose_answer = False
    ff.fail["ops"] = "files_unreachable"                     # nothing applied, nothing answered
    r = run(ex.file_item(dec(), it(u, "Lost.pdf"), approved=True))
    assert not r.ok and r.code == "unknown" and log.get(r.log_id)["state"] == "unknown"
    assert ff.items["houses"][u]["parent"] == INBOX


def test_without_a_tap_only_live_auto_decisions_with_no_reason_to_ask_act(world, monkeypatch):
    ff, log, ex = world
    u = ff.add("houses", INBOX, "A.pdf", b"a")
    assert run(ex.file_item(dec(kind="ask"), it(u, "A.pdf"), approved=False)).code == "needs_tap"
    assert run(ex.file_item(dec(kind="file", mode="auto", must=["first_into_folder"]), it(u, "A.pdf"), approved=False)).code == "needs_tap"
    monkeypatch.setenv("FILING_MODE", "propose")
    assert run(ex.file_item(dec(kind="file", mode="auto"), it(u, "A.pdf"), approved=False)).code == "needs_tap", "propose never acts alone"
    monkeypatch.setenv("FILING_MODE", "live")
    r = run(ex.file_item(dec(kind="file", mode="silent"), it(u, "A.pdf"), approved=False))
    assert r.ok and log.get(r.log_id)["decided_by"] == "rule:r1" and log.get(r.log_id)["mode"] == "silent"


def test_an_item_a_filer_placed_is_not_moved_again_for_30_days_except_by_a_person(world):
    ff, log, ex = world
    u = ff.add("houses", INBOX, "Loop.pdf", b"loop")
    assert run(ex.file_item(dec(kind="file", mode="auto"), it(u, "Loop.pdf"), approved=False)).ok
    ff.items["houses"][u]["parent"] = INBOX                  # it lands in an inbox again (say, a sync client put it back)
    assert run(ex.file_item(dec(kind="file", mode="auto"), it(u, "Loop.pdf"), approved=False)).code == "loop_guard"
    assert run(ex.file_item(dec(uid=TAXES), it(u, "Loop.pdf"), approved=True)).ok, "a person's card moves it"


def test_the_rate_limit_and_the_reserved_names(world, monkeypatch):
    ff, log, ex = world
    monkeypatch.setattr(X, "MAX_PER_HOUR", 2)
    for i in range(2):
        u = ff.add("houses", INBOX, f"F{i}.pdf", bytes([i]))
        assert run(ex.file_item(dec(), it(u, f"F{i}.pdf"), approved=True)).ok
    u = ff.add("houses", INBOX, "F9.pdf", b"9")
    assert run(ex.file_item(dec(), it(u, "F9.pdf"), approved=True)).code == "rate_limited"
    r = ff.add("houses", "root-h", ".eri-filing.json", b"{}")
    assert run(ex.file_item(dec(), it(r, ".eri-filing.json"), approved=True)).code == "reserved_name"


def test_without_the_key_nothing_is_done_because_nothing_could_be_undone(world, monkeypatch):
    ff, log, ex = world
    monkeypatch.undo()
    monkeypatch.setenv("FILING_MODE", "live")
    monkeypatch.delenv("MAIL_STORE_KEY_FILE", raising=False)
    u = ff.add("houses", INBOX, "K.pdf", b"k")
    r = run(ex.file_item(dec(), it(u, "K.pdf"), approved=True))
    assert r.code == "store_unavailable" and ff.items["houses"][u]["parent"] == INBOX


# ── undo ────────────────────────────────────────────────────────────────────

def test_undo_of_a_move_returns_the_item_with_its_original_name_and_is_itself_a_row(world):
    ff, log, ex = world
    ff.add("houses", BILLS, "Gas bill.pdf", b"other")
    u = ff.add("houses", INBOX, "Gas bill.pdf", b"gas")
    r = run(ex.file_item(dec(), it(u), approved=True))
    assert ff.items["houses"][u]["name"] == "Gas bill (2).pdf"
    ur = run(ex.undo(r.log_id))
    assert ur.ok and ff.items["houses"][u]["parent"] == INBOX and ff.items["houses"][u]["name"] == "Gas bill.pdf"
    assert log.get(r.log_id)["state"] == "undone"
    undo_row = log.get(ur.log_id)
    assert undo_row["undo_of"] == r.log_id and undo_row["state"] == "done"
    assert run(ex.undo(r.log_id)).code == "not_undoable", "twice is not twice"
    assert run(ex.undo("nope")).code == "no_such_row"


def test_undo_is_refused_after_a_human_moved_it_and_goes_to_the_inbox_when_the_folder_is_gone(world):
    ff, log, ex = world
    u = ff.add("houses", INBOX, "H.pdf", b"h")
    r = run(ex.file_item(dec(), it(u, "H.pdf"), approved=True))
    ff.items["houses"][u]["parent"] = TAXES                  # the person moved it
    res = run(ex.undo(r.log_id))
    assert res.code == "moved_by_person" and ff.items["houses"][u]["parent"] == TAXES and log.get(r.log_id)["state"] == "done"
    ff.mkdir("houses", "d-temp", "Temp", "root-h")
    w = ff.add("houses", "d-temp", "W.pdf", b"w")
    r2 = run(ex.file_item(dec(), it(w, "W.pdf"), approved=True))
    ff.items["houses"].pop("d-temp")                          # its original folder was deleted
    assert run(ex.undo(r2.log_id)).ok and ff.items["houses"][w]["parent"] == INBOX


def test_undo_of_a_save_sends_the_saved_file_to_the_trash_only_if_it_is_still_the_one_saved(world):
    ff, log, ex = world
    r = run(ex.save_bytes(dec(), D.Item(source="mail_attachment", name="Bill.pdf", sender="billing@energy.example.org"), b"mail bytes", "Bill.pdf", approved=True, source_ref="mid:1/a1"))
    assert r.ok
    saved = log.get(r.log_id)["item_uid_new"]
    assert ff.items["houses"][saved]["parent"] == BILLS
    assert run(ex.undo(r.log_id)).ok and ff.items["houses"][saved].get("deleted") and ff.trash
    r2 = run(ex.save_bytes(dec(), D.Item(source="mail_attachment", name="Bill.pdf"), b"second", "Bill.pdf", approved=True, source_ref="mid:2/a1"))
    ff.items["houses"][log.get(r2.log_id)["item_uid_new"]]["hash"] = "changed-by-a-person"
    assert run(ex.undo(r2.log_id)).code == "moved_by_person"


# ── across spaces ───────────────────────────────────────────────────────────

def cross(ff, ex, approved=True):
    u = ff.add("houses", INBOX, "Contract.pdf", b"contract bytes")
    d = dec(space="family", uid="f-docs")
    return u, run(ex.file_item(d, it(u, "Contract.pdf"), approved=approved))


def test_a_cross_space_filing_always_asks(world):
    ff, log, ex = world
    u, r = cross(ff, ex, approved=False)
    assert r.code == "needs_tap" and ff.items["houses"][u]["parent"] == INBOX and not any(c[0] == "put" for c in ff.calls)


def test_a_cross_space_filing_copies_verifies_then_trashes_the_source(world):
    ff, log, ex = world
    u, r = cross(ff, ex)
    assert r.ok
    row = log.get(r.log_id)
    assert row["kind"] == "copy_delete" and row["state"] == "done" and row["trash_id"] and row["item_uid_new"]
    assert ff.items["houses"][u].get("deleted") and ff.items["family"][row["item_uid_new"]]["data"] == b"contract bytes"
    order = [c[0] for c in ff.calls if c[0] in ("put", "ops")]
    assert order == ["put", "ops"], "the copy exists before the source is touched"
    ur = run(ex.undo(r.log_id))
    assert ur.ok and not ff.items["houses"][u].get("deleted") and ff.items["family"][row["item_uid_new"]].get("deleted")


@pytest.mark.parametrize("where,check", [("download", "untouched"), ("put", "untouched"), ("verify", "untouched"), ("trash", "two_copies")])
def test_a_failure_at_each_step_of_a_cross_space_copy_leaves_a_correct_state(world, where, check):
    ff, log, ex = world
    u = ff.add("houses", INBOX, "Contract.pdf", b"contract bytes")
    if where == "download":
        ff.fail["download"] = "files_unreachable"
    elif where == "put":
        ff.fail["put"] = "files_error"
    elif where == "verify":
        orig = ff.put

        async def corrupt(space, folder, name, data, op_id, if_match=None):
            return await orig(space, folder, name, data + b"!", op_id)
        ff.put = corrupt
    elif where == "trash":
        ff.fail["ops"] = "files_error"
    r = run(ex.file_item(dec(space="family", uid="f-docs"), it(u, "Contract.pdf"), approved=True))
    assert not r.ok
    row = log.get(r.log_id)
    assert row["state"] == "failed"
    if check == "untouched":
        assert not ff.items["houses"][u].get("deleted") and ff.items["houses"][u]["parent"] == INBOX, "the source is untouched"
    else:
        assert r.code == "two_copies" and not ff.items["houses"][u].get("deleted") and row["note"].startswith("copy_left")
    assert not ff.trash or check == "x"


# ── the pins ────────────────────────────────────────────────────────────────

SRC = pathlib.Path(X.__file__).read_text()


def test_the_executor_has_exactly_one_delete_and_exactly_two_places_that_call_it():
    assert len(re.findall(r'"delete"', SRC)) == 1, "the verb exists in one place"
    assert len(re.findall(r"await self\._trash_own\(", SRC)) == 2, "_trash_own is called from two places: the source of a verified copy, and `_trash_created`"
    assert len(re.findall(r"await self\._trash_created\(", SRC)) == 2, "`_trash_created` (undoing what the filer created) is used by the two undos that create"
    assert ".delete(" not in SRC and "port.delete" not in SRC, "the port's name-based delete is never used"
    assert '"replace"' not in SRC, "a move never asks to replace"


def test_no_filing_module_other_than_files_port_issues_a_write_verb_over_http():
    for f in pathlib.Path(X.__file__).parent.glob("*.py"):
        text = f.read_text()
        assert not re.search(r"\.(post|put|patch|delete)\(\s*[\"']http", text), f.name
        assert "httpx" not in text, f.name
