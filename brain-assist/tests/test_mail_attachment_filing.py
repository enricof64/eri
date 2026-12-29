# SPDX-License-Identifier: MPL-2.0
"""Attachments into the right ERI Files folder (SPEC §941.3.8): proposals only, approved by a person, saved with the person's own access,
idempotent, undoable, sensitive documents kept to the person's own space, rules learned and editable. The Files server and the model are
fakes; invented mail, folders and text only."""
import json
import logging
import os
import pathlib

import pytest

from assist import attachment_gate, files_session
from assist.attachment_gate import Verdict
from assist.mailclient import filing as F, service as V
from conftest import bearer
from test_mail_attachment_text import IM, get, settle, tree_bytes
from test_mail_attachment_text import ab  # noqa: F401 - the fixture: an in-memory mailbox with attachment bytes and a fake gate
from test_mail_client_routes import env as env_routes  # noqa: F401 - the fixture `ab` is built on

REAL_LLM = F._llm
PDF = b"%PDF-1.4 fake home insurance"
CANARY = "obsidianfolder"


class FakeFiles:
    """An in-memory ERI Files: spaces, folders (uid -> children), files, and a log of every call."""

    def __init__(self, person="erin"):
        self.person = person
        self.spaces_ = [{"name": "erin-docs", "kind": "personal", "scope": person, "writable": True, "root": "root-e"},
                        {"name": "family", "kind": "shared", "scope": "family", "writable": True, "root": "root-f"},
                        {"name": "frank-docs", "kind": "personal", "scope": "frank", "writable": False, "root": "root-x"}]
        self.dirs = {"root-e": [("d-house", "Housing"), ("d-health", "Health")], "d-house": [("d-ins", "Home insurance")], "d-health": [],
                     "d-ins": [], "root-f": [("f-ins", "Home insurance (family)")], "f-ins": [], "root-x": [("x-ins", "Insurance")], "x-ins": []}
        self.files = {}        # folder uid -> {name: (id, bytes)}
        self.log = []
        self.fail = None
        self.fail_patch = False

    async def spaces(self):
        self.log.append("spaces")
        return self.spaces_

    async def children(self, space, parent, after=None):
        self.log.append(("children", space, parent))
        items = [{"id": u, "name": n, "is_dir": True} for u, n in self.dirs.get(parent, [])]
        items += [{"id": i, "name": n, "is_dir": False, "size": len(b)} for n, (i, b) in self.files.get(parent, {}).items()]
        return {"items": items, "next": None}

    async def put(self, space, folder, name, data, op_id):
        self.log.append(("put", space, folder, name, op_id))
        if self.fail:
            raise F.FilesError(self.fail)
        if name in self.files.setdefault(folder, {}):
            raise F.FilesError("files_conflict")
        self.files[folder][name] = (f"file-{len(self.log)}", data)
        return {"id": self.files[folder][name][0]}

    async def doc_patch(self, space, uid, fields):
        self.log.append(("doc_patch", space, uid, fields))
        if self.fail_patch:
            raise F.FilesError("files_error")

    async def delete(self, space, folder, name, op_id):
        self.log.append(("delete", space, folder, name))
        self.files[folder].pop(name, None)


@pytest.fixture
def world(ab, client, monkeypatch):                                 # noqa: F811
    ff = FakeFiles()
    monkeypatch.setattr(F, "port_factory", lambda person, token: ff)
    monkeypatch.setattr(files_session, "mint", lambda p, tok, now: {"token": "session-jwt-not-real"})
    monkeypatch.setenv("MAIL_ATTACHMENT_FILING", "1")
    monkeypatch.setenv("MAIL_FILING_FILES_URL", "http://files.example:8795")
    F.reset()
    ab.gate.texts[PDF] = f"Home insurance policy {CANARY} Acme Assurance annual premium"
    ab.put("f:300", "policy.pdf", PDF, subject="Your home insurance")
    ab.put("f:300", "logo.png", b"x" * 50, "image/png")
    ab.put("f:300", "setup.exe", b"MZ", "application/octet-stream")
    get(client, f"/mailboxes/{IM.name}/messages")
    settle(client)
    seen = {}

    async def llm(system, user, audience):
        seen["system"], seen["user"] = system, user
        ns = [int(l.split(".")[0]) for l in user.splitlines() if l.endswith("Housing / Home insurance") or l.endswith("Health / Home insurance")]
        return seen.get("reply") or {"choices": [{"n": n, "confidence": 0.9, "reason": "insurance policy"} for n in ns[:1]], "sensitive": "none"}
    monkeypatch.setattr(F, "_llm", llm)
    ff.seen = seen
    ff.gate = ab.gate
    yield ff


def post(client, path, body=None, tok="sbmcp_erin"):
    return client.post("/v1/mail" + path, json=body if body is not None else {}, headers=bearer(tok))


def propose(client):
    r = post(client, f"/mailboxes/{IM.name}/messages/f:300/filing")
    assert r.status_code == 200, r.text
    return r.json()


def test_it_is_off_until_the_operator_turns_it_on_and_nothing_is_asked(client, world, monkeypatch):
    monkeypatch.delenv("MAIL_ATTACHMENT_FILING")
    r = post(client, f"/mailboxes/{IM.name}/messages/f:300/filing")
    assert r.status_code == 409 and r.json()["error"]["code"] == "mail.filing_off" and not world.log
    st = get(client, "/filing").json()
    assert st["available"] is False


def test_a_proposal_names_the_live_folder_and_never_saves(client, world):
    got = propose(client)
    assert sorted(s["reason"] for s in got["skipped"]) == ["not_a_document", "small_image"]
    item = got["items"][0]
    assert item["state"] == "proposed" and item["attachment"]["name"] == "policy.pdf"
    s = item["suggestions"][0]
    assert s["path"] == ["Housing", "Home insurance"] and s["space"] == "erin-docs" and s["confidence"] == 0.9 and len(item["suggestions"]) <= 3
    assert not any(c[0] in ("put", "delete") for c in world.log if isinstance(c, tuple))
    assert "frank-docs" not in json.dumps(got) and "Insurance" not in [x["path"][-1] for x in item["suggestions"] if x["space"] == "frank-docs"]
    assert world.seen["user"].count("<dati_esterni") == 1 and CANARY in world.seen["user"]          # the text reaches the LOCAL model, as data
    assert "Choose ONLY from the numbered folders" in world.seen["system"]
    again = get(client, f"/mailboxes/{IM.name}/messages/f:300/filing").json()
    assert again["items"][0]["id"] == item["id"]


def test_the_model_can_only_pick_a_numbered_folder_never_a_path(client, world):
    world.seen["reply"] = {"choices": [{"n": 999, "confidence": 1, "reason": "x"}, {"n": "../../etc", "confidence": 1},
                                       {"path": "/etc/passwd", "confidence": 1}], "sensitive": "none"}
    item = propose(client)["items"][0]
    assert item["suggestions"] == []


def test_a_sensitive_document_is_never_offered_a_shared_space_unless_the_person_said_so(client, world):
    tree = world.dirs
    tree["root-f"].append(("f-health", "Medical Housing / Home insurance"))
    world.seen["reply"] = None

    async def llm(system, user, audience):
        ns = [int(l.split(".")[0]) for l in user.splitlines() if "Home insurance" in l and l[:1].isdigit()]
        return {"choices": [{"n": n, "confidence": 0.9 - i / 10, "reason": "r"} for i, n in enumerate(ns)], "sensitive": "health"}
    F._llm = llm
    sug = propose(client)["items"][0]["suggestions"]
    assert sug and all(s["space"] == "erin-docs" for s in sug)
    fam = next(f for f in F._CACHE["erin"][1].folders if f.space == "family" and f.path == ("Home insurance (family)",))
    r = client.put(f"/v1/mail/filing/hints/{fam.uid}", json={"text": "family papers", "sensitive_ok": True}, headers=bearer("sbmcp_erin"))
    assert r.status_code == 200 and r.json()["hint"]["sensitive_ok"] is True
    F.refresh("erin")
    assert any(s["space"] == "family" for s in propose(client)["items"][0]["suggestions"])


def test_approve_saves_once_with_the_persons_access_and_a_second_tap_is_the_same_file(client, world):
    item = propose(client)["items"][0]
    folder = item["suggestions"][0]["uid"]
    body = {"nonce": item["nonce"], "folder": folder}
    r = post(client, f"/mailboxes/{IM.name}/filing/{item['id']}/approve", body)
    assert r.status_code == 200 and r.json()["state"] == "saved" and r.json()["saved"]["name"] == "policy.pdf"
    assert world.files["d-ins"]["policy.pdf"][1] == PDF
    puts = [c for c in world.log if isinstance(c, tuple) and c[0] == "put"]
    assert len(puts) == 1 and puts[0][1] == "erin-docs" and len(puts[0][4]) == 40
    again = post(client, f"/mailboxes/{IM.name}/filing/{item['id']}/approve", body)
    assert again.status_code == 200 and again.json()["saved"] == r.json()["saved"]
    assert len([c for c in world.log if isinstance(c, tuple) and c[0] == "put"]) == 1
    assert [c["channel"] for c in _gate_calls(world)][-1] == "share"                                   # scanned before it left


def _gate_calls(world):
    return world.gate.calls


def test_a_lost_answer_is_adopted_not_duplicated_and_a_name_clash_gets_a_suffix(client, world):
    item = propose(client)["items"][0]
    world.files["d-ins"] = {"policy.pdf": ("file-old", PDF)}                                            # the same bytes are already there
    r = post(client, f"/mailboxes/{IM.name}/filing/{item['id']}/approve", {"nonce": item["nonce"], "folder": item["suggestions"][0]["uid"]})
    assert r.json()["saved"]["id"] == "file-old" and not [c for c in world.log if isinstance(c, tuple) and c[0] == "put"]
    post(client, f"/mailboxes/{IM.name}/filing/{item['id']}/undo", {"nonce": item["nonce"]})
    item = propose(client)["items"][0]
    world.files["d-ins"] = {"policy.pdf": ("file-other", b"different bytes")}
    r = post(client, f"/mailboxes/{IM.name}/filing/{item['id']}/approve", {"nonce": item["nonce"], "folder": item["suggestions"][0]["uid"]})
    assert r.status_code == 200 and r.json()["saved"]["name"] == "policy (2).pdf"
    assert world.files["d-ins"]["policy.pdf"][1] == b"different bytes"                                  # nothing was overwritten


def test_the_origin_of_the_mail_goes_on_the_saved_file_card_and_a_failure_does_not_undo_the_save(client, world):
    item = propose(client)["items"][0]
    r = post(client, f"/mailboxes/{IM.name}/filing/{item['id']}/approve", {"nonce": item["nonce"], "folder": item["suggestions"][0]["uid"]})
    assert r.status_code == 200 and "sha256" not in json.dumps(r.json())
    patches = [c for c in world.log if isinstance(c, tuple) and c[0] == "doc_patch"]
    assert len(patches) == 1 and patches[0][1] == "erin-docs" and patches[0][2] == r.json()["saved"]["id"]
    assert "Your home insurance" in patches[0][3]["summary"] and len(patches[0][3]["summary"]) <= 500
    post(client, f"/mailboxes/{IM.name}/filing/{item['id']}/undo", {"nonce": item["nonce"]})
    world.fail_patch = True
    item = propose(client)["items"][0]
    r = post(client, f"/mailboxes/{IM.name}/filing/{item['id']}/approve", {"nonce": item["nonce"], "folder": item["suggestions"][0]["uid"]})
    assert r.status_code == 200 and r.json()["state"] == "saved"


def test_to_sort_saves_into_the_inbox_role_folder_of_the_own_space_or_says_there_is_none(client, world, monkeypatch):
    from assist.filing import proposer as PR
    item = propose(client)["items"][0]
    base = f"/mailboxes/{IM.name}/filing/{item['id']}/approve"

    class Ctx:
        spaces = [type("Sp", (), {"name": "erin-docs", "own": True})()]
        inbox = {}

    async def none(port, person, *a, **k):
        return Ctx()
    monkeypatch.setattr(PR, "load_context", none)
    r = post(client, base, {"nonce": item["nonce"], "to_sort": True})
    assert r.status_code == 409 and r.json()["error"]["code"] == "mail.filing_no_inbox" and not world.files.get("d-health")
    Ctx.inbox = {"erin-docs": "d-health"}
    r = post(client, base, {"nonce": item["nonce"], "to_sort": True})
    assert r.status_code == 200 and r.json()["saved"]["to_sort"] is True and r.json()["saved"]["folder"] == "d-health"
    assert world.files["d-health"]["policy.pdf"][1] == PDF
    again = post(client, base, {"nonce": item["nonce"], "to_sort": True})
    assert again.json()["saved"] == r.json()["saved"] and len([c for c in world.log if isinstance(c, tuple) and c[0] == "put"]) == 1


def test_the_same_content_saved_from_another_message_into_the_same_folder_is_not_a_second_copy(client, world, ab):     # noqa: F811
    item = propose(client)["items"][0]
    folder = item["suggestions"][0]["uid"]
    r = post(client, f"/mailboxes/{IM.name}/filing/{item['id']}/approve", {"nonce": item["nonce"], "folder": folder})
    assert r.status_code == 200
    ab.put("f:301", "policy-copy.pdf", PDF, subject="Same document again")
    get(client, f"/mailboxes/{IM.name}/messages")
    settle(client)
    r2 = post(client, f"/mailboxes/{IM.name}/messages/f:301/filing")
    it2 = [i for i in r2.json()["items"]][0]
    ok = post(client, f"/mailboxes/{IM.name}/filing/{it2['id']}/approve", {"nonce": it2["nonce"], "folder": folder})
    assert ok.status_code == 200 and ok.json()["saved"]["id"] == r.json()["saved"]["id"] and ok.json()["saved"]["adopted"] is True
    assert len([c for c in world.log if isinstance(c, tuple) and c[0] == "put"]) == 1
    undo = post(client, f"/mailboxes/{IM.name}/filing/{it2['id']}/undo", {"nonce": it2["nonce"]})
    assert undo.status_code == 200 and "policy.pdf" in world.files["d-ins"]            # undoing the twin leaves the file the first proposal saved


def test_refusals_unknown_folder_unwritable_space_bad_nonce_gate_off_blocked_file(client, world, monkeypatch):
    item = propose(client)["items"][0]
    base = f"/mailboxes/{IM.name}/filing/{item['id']}/approve"
    ok_folder = item["suggestions"][0]["uid"]
    assert post(client, base, {"nonce": "wrong", "folder": ok_folder}).json()["error"]["code"] == "mail.filing_bad_nonce"
    assert post(client, base, {"nonce": "n\u00f6nce-\u2713", "folder": ok_folder}).json()["error"]["code"] == "mail.filing_bad_nonce"    # non-ASCII: a refusal, not a 500
    assert post(client, base, {"nonce": item["nonce"], "folder": "x-ins"}).json()["error"]["code"] == "mail.filing_folder_gone"    # frank's, unwritable
    assert post(client, base, {"nonce": item["nonce"]}).status_code == 422
    world.gate.reply = Verdict("blocked", reason="malware")
    r = post(client, base, {"nonce": item["nonce"], "folder": ok_folder})
    assert r.status_code == 422 and r.json()["error"]["code"] == "mail.attachment_blocked"
    world.gate.reply = None
    monkeypatch.delenv("ATTACH_GATE_URL")
    assert post(client, base, {"nonce": item["nonce"], "folder": ok_folder}).json()["error"]["code"] == "mail.filing_gate_needed"
    monkeypatch.setenv("ATTACH_GATE_URL", "http://gate.example:8795")
    world.fail = "files_forbidden"
    r = post(client, base, {"nonce": item["nonce"], "folder": ok_folder})
    assert r.status_code == 403 and r.json()["error"]["code"] == "mail.files_forbidden"
    assert not world.files.get("d-ins")


def test_undo_removes_the_file_and_the_habit_but_never_a_file_the_person_replaced(client, world):
    item = propose(client)["items"][0]
    f = item["suggestions"][0]["uid"]
    post(client, f"/mailboxes/{IM.name}/filing/{item['id']}/approve", {"nonce": item["nonce"], "folder": f})
    assert get(client, "/filing/rules").json()["rules"][0]["count"] == 1
    r = post(client, f"/mailboxes/{IM.name}/filing/{item['id']}/undo", {"nonce": item["nonce"]})
    assert r.json()["state"] == "undone" and "policy.pdf" not in world.files["d-ins"]
    assert get(client, "/filing/rules").json()["rules"] == []
    item = propose(client)["items"][0]
    post(client, f"/mailboxes/{IM.name}/filing/{item['id']}/approve", {"nonce": item["nonce"], "folder": f})
    world.files["d-ins"]["policy.pdf"] = ("file-new", b"the person's own newer file")
    post(client, f"/mailboxes/{IM.name}/filing/{item['id']}/undo", {"nonce": item["nonce"]})
    assert world.files["d-ins"]["policy.pdf"][1] == b"the person's own newer file"


def test_a_learned_rule_is_offered_next_time_and_is_editable(client, world, ab):          # noqa: F811
    item = propose(client)["items"][0]
    other = next(f for f in F._CACHE["erin"][1].folders if f.path == ("Health",))
    assert post(client, f"/mailboxes/{IM.name}/filing/{item['id']}/approve", {"nonce": item["nonce"], "folder": other.uid}).status_code == 200
    rules = get(client, "/filing/rules").json()["rules"]
    assert len(rules) == 1 and rules[0]["domain"] == "example.test" and rules[0]["ext"] == "pdf" and rules[0]["path"] == ["Health"]
    ab.put("f:310", "second.pdf", b"%PDF second", subject="Another insurance paper")           # the same sender and type, a new message
    post(client, f"/mailboxes/{IM.name}/sync", {"force": True})
    settle(client)
    r = post(client, f"/mailboxes/{IM.name}/messages/f:310/filing")
    item2 = r.json()["items"][0]
    habit = next(s for s in item2["suggestions"] if s["uid"] == other.uid)
    assert habit["reason"] == "rule" and habit["confidence"] == 0.65
    assert client.delete(f"/v1/mail/filing/rules/{rules[0]['id']}", headers=bearer("sbmcp_erin")).json()["deleted"] is True
    assert get(client, "/filing/rules").json()["rules"] == []
    raw = pathlib.Path(F._prefs_path("erin")).read_text()
    assert CANARY not in raw and "policy" not in raw and "second" not in raw                  # habits hold no document text


def test_the_tree_is_live_a_moved_folder_changes_the_path_not_the_rule(client, world):
    item = propose(client)["items"][0]
    f = item["suggestions"][0]["uid"]
    client.put(f"/v1/mail/filing/hints/{f}", json={"text": "insurance papers"}, headers=bearer("sbmcp_erin"))
    world.dirs["d-house"] = []                                                      # the person reorganised: the folder moved under Health
    world.dirs["d-health"] = [("d-ins", "Home insurance")]
    tree = get(client, "/filing/tree?refresh=true").json()
    moved = next(x for x in tree["folders"] if x["id"] == f)
    assert moved["path"] == ["Health", "Home insurance"] and moved["hint"]["text"] == "insurance papers"       # the hint followed the uid
    prefs = pathlib.Path(F._prefs_path("erin")).read_text()
    assert "Housing" not in prefs and "Health" not in prefs                         # no path is ever stored


def test_hints_can_switch_a_folder_off_and_are_bounded(client, world):
    item = propose(client)["items"][0]
    f = item["suggestions"][0]["uid"]
    client.put(f"/v1/mail/filing/hints/{f}", json={"off": True}, headers=bearer("sbmcp_erin"))
    F.refresh("erin")
    assert all(s["uid"] != f for s in propose(client)["items"][0]["suggestions"])
    r = client.put(f"/v1/mail/filing/hints/{f}", json={"text": "x" * 500}, headers=bearer("sbmcp_erin"))
    assert r.status_code == 422


def test_dismiss_keeps_nothing_saved_and_a_removed_message_removes_its_proposals(client, world):
    item = propose(client)["items"][0]
    r = post(client, f"/mailboxes/{IM.name}/filing/{item['id']}/dismiss", {"nonce": item["nonce"]})
    assert r.json()["state"] == "dismissed" and not world.files
    st = V._STORES[("erin", IM.name)]
    st.remove(["f:300"])
    assert F.Proposals(st).get(item["id"]) is None
    assert CANARY.encode() not in tree_bytes(st.dir).lower() and b"policy.pdf" not in tree_bytes(st.dir).lower()


def test_no_agent_or_service_token_reaches_any_filing_route_and_nothing_logs_content(client, world, caplog):
    item = propose(client)["items"][0]
    for tok in ("sbmcp_all", "sbmcp_lan", "sbmcp_x_pi", "sbmcp_x_hermes", "sbmcp_x_mcp-erin", "sbmcp_bot"):
        for method, path, body in (("get", "/filing", None), ("get", "/filing/tree", None), ("get", "/filing/rules", None),
                                   ("post", f"/mailboxes/{IM.name}/messages/f:300/filing", {}),
                                   ("post", f"/mailboxes/{IM.name}/filing/{item['id']}/approve", {"nonce": item["nonce"], "folder": "d-ins"})):
            r = getattr(client, method)("/v1/mail" + path, headers=bearer(tok), **({"json": body} if body is not None else {}))
            assert r.status_code == 403 and r.json()["error"]["code"] == "mail.person_only", (tok, path)
    assert not any(isinstance(c, tuple) and c[0] == "put" for c in world.log)
    caplog.set_level(logging.DEBUG)
    post(client, f"/mailboxes/{IM.name}/filing/{item['id']}/approve", {"nonce": item["nonce"], "folder": item["suggestions"][0]["uid"]})
    logs = "\n".join(r.getMessage() for r in caplog.records).lower()
    assert CANARY not in logs and "policy.pdf" not in logs and "home insurance" not in logs


def test_a_cloud_model_is_refused_even_if_the_mailbox_allows_cloud(client, world, monkeypatch):
    from assist.mailclient import assist as AI
    from assist.mailclient.ai import core
    monkeypatch.setattr(F, "_llm", REAL_LLM)                     # the real one, not the fake model
    monkeypatch.setattr(AI, "is_cloud", lambda m: True)
    monkeypatch.setattr(core, "gate", lambda model, aud: {"name": model, "local": False})
    r = post(client, f"/mailboxes/{IM.name}/messages/f:300/filing")
    assert r.status_code == 403 and r.json()["error"]["code"] == "mail.filing_local_only"


async def _no_model(system, user, audience):
    from assist.errors import ApiError
    raise ApiError(503, "mail.ai_unavailable", "x")


def test_without_a_model_the_name_match_is_offered_as_weak_and_said_so(client, world, monkeypatch):
    monkeypatch.setattr(F, "_llm", _no_model)
    item = propose(client)["items"][0]
    assert item["classifier"] == "unavailable" and all(s["confidence"] <= 0.3 for s in item["suggestions"])


def test_the_files_client_speaks_the_native_api_with_the_session_token_only():
    import asyncio
    import httpx
    seen = []

    def handler(req: httpx.Request):
        seen.append(req)
        return httpx.Response(200, json={"spaces": [], "items": [], "id": "i1"})
    port = F.HttpFilesPort("http://files.example:8795", "sess-not-real", httpx.MockTransport(handler))

    async def go():
        await port.spaces()
        await port.children("erin-docs", "u1", "after")
        await port.put("erin-docs", "u1", "a b.pdf", b"x", "op1")
        await port.delete("erin-docs", "u1", "a b.pdf", "op2")
    asyncio.run(go())
    assert [r.method for r in seen] == ["GET", "GET", "PUT", "POST"]
    assert all(r.headers["authorization"] == "Bearer sess-not-real" for r in seen)
    put = seen[2]
    assert put.url.path == "/v1/files/erin-docs/content" and put.url.params["root"] == "u1" and put.url.params["path"] == "a b.pdf"
    assert put.headers["x-op-id"] == "op1" and put.headers["if-none-match"] == "*"
    assert json.loads(seen[3].content)["ops"][0] == {"op": "delete", "path": "a b.pdf", "root": "u1", "op_id": "op2"}
    with pytest.raises(F.FilesError):
        F.HttpFilesPort("ftp://x", "t")


def test_nothing_is_proposed_from_junk_or_bulk_mail_and_decorative_pictures_are_skipped(client, world, monkeypatch):
    monkeypatch.setattr(V, "verdict_of", lambda env, box: ("newsletter", 0.9, "list_header", 1))
    got = propose(client)
    assert got["items"] == [] and {s["reason"] for s in got["skipped"]} == {"junk_mail"}
    assert not any(isinstance(c, tuple) and c[0] == "put" for c in world.log)
    for label in ("spam", "promotions", "phishing_suspected"):
        monkeypatch.setattr(V, "verdict_of", lambda env, box, _l=label: (_l, 0.9, "x", 1))
        assert propose(client)["items"] == []
    monkeypatch.setattr(V, "verdict_of", lambda env, box: ("fyi", 0.9, "known", 1))
    assert len(propose(client)["items"]) == 1                   # an ordinary message from a known person still gets its proposal
    from types import SimpleNamespace as NS
    assert F.message_relevance(NS(list_id="<news.example.org>"), "fyi") == "bulk_mail"
    assert F.message_relevance(NS(list_id=""), "updates") is None            # a receipt or a bill is an «update»: it stays eligible
    big = 80 * 1024
    for name in ("logo.png", "Signature-2.jpg", "image003.png", "linkedin_icon.png", "banner.jpg"):
        assert F.is_useful(NS(name=name, size=big)) == "decorative_image", name
    assert F.is_useful(NS(name="scan of the lease.jpg", size=big)) is None
    assert F.is_useful(NS(name="invite.ics", size=900)) == "not_a_document" and F.is_useful(NS(name="card.vcf", size=900)) == "not_a_document"
