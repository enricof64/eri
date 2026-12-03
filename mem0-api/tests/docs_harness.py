# SPDX-License-Identifier: AGPL-3.0-only
"""Decisions, documents, attachments, the project's memories and the recent
activity (SPEC §61): the in-memory double of ``project_docs.PgDocStore`` and the
scenarios, run offline (``test_project_docs_api.py``) and on real Postgres
(``pg_tickets_check.py``). Fictional people and texts («Acme Care»)."""
from __future__ import annotations

import copy
import itertools
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Mapping

from fastapi.testclient import TestClient

import project_docs as api
from tickets_harness import H, SVC, _new, code

SHA = "ab" * 32


def ta_id(n: int) -> str:
    return "ta_01J" + format(n, "023d").replace("0", "A")[:23]


class MemoryDocStore:
    def __init__(self, space_store):
        self.sp = space_store
        self.docs: Dict[str, Dict[str, Any]] = {}
        self._clock = itertools.count(1)

    def _now(self):
        return datetime(2026, 10, 15, 9, 0, tzinfo=timezone.utc) + timedelta(milliseconds=next(self._clock))

    def _out(self, d):
        p = self.sp.projects.get(d["project_id"])
        if not p:
            return None
        o = copy.deepcopy(d)
        o["created_at"], o["updated_at"] = o["created_at"].isoformat(), o["updated_at"].isoformat()
        o["space_id"] = p["space_id"]
        return o

    def doc_count(self, pid):
        return sum(1 for d in self.docs.values() if d["project_id"] == pid)

    def list_docs(self, sid, pid, kind, status, q, limit):
        rows = []
        for d in self.docs.values():
            o = self._out(d)
            if not o or o["space_id"] != sid or o["project_id"] != pid:
                continue
            if (kind and o["kind"] != kind) or (status and o["status"] != status):
                continue
            if q and not set(q.lower().split()) <= set((o["title"] + " " + o["body"]).lower().split()):
                continue
            rows.append((d["updated_at"], d["id"], o))
        rows.sort(key=lambda x: (x[0], x[1]), reverse=True)
        return [o for _a, _b, o in rows[:limit]]

    def get_doc(self, sid, did):
        d = self.docs.get(did)
        o = self._out(d) if d else None
        return o if o and o["space_id"] == sid else None

    def create_doc(self, row):
        n = 1 + max((d["number"] for d in self.docs.values()
                     if d["project_id"] == row["project_id"] and d["kind"] == row["kind"]), default=0)
        now = self._now()
        self.docs[row["id"]] = {**row, "number": n, "version": 1, "updated_by": None,
                                "created_at": now, "updated_at": now}
        if row.get("supersedes") and row["status"] == "accepted":
            self._supersede(row["supersedes"], row["author"])
        return row["id"]

    def _supersede(self, did, who):
        o = self.docs.get(did)
        if o and o["kind"] == "decision":
            o.update(status="superseded", version=o["version"] + 1, updated_at=self._now(), updated_by=who)

    def update_doc(self, did, version, fields, who, supersede=None):
        d = self.docs.get(did)
        if not d or d["version"] != int(version):
            return False
        d.update(fields)
        d.update(version=d["version"] + 1, updated_at=self._now(), updated_by=who)
        if supersede:
            self._supersede(supersede, who)
        return True

    def delete_doc(self, did):
        return self.docs.pop(did, None) is not None


def scenario_docs(c: TestClient, w: Mapping[str, Any]) -> None:
    """Decisions and documents: numbering, statuses, supersession, versions,
    rights, isolation, the project-delete guard."""
    sid, acme, gamma = w["ws"], w["Acme Care"], w["Gamma"]
    base = f"/v1/spaces/{sid}/projects/{acme}/docs"
    r = c.post(base, headers=H("bob"), json={"kind": "decision", "title": "Usiamo Postgres",
                                            "body": "Perché i progetti sono già lì."})
    assert r.status_code == 201, r.text
    d1 = r.json()
    assert d1["key"] == "ADR-1" and d1["status"] == "proposed" and d1["author"] == "bob"
    d2 = c.post(base, headers=H("bob"), json={"kind": "decision", "title": "Polling di default",
                                             "status": "accepted"}).json()
    assert d2["key"] == "ADR-2"
    doc = c.post(base, headers=H("bob"), json={"kind": "doc", "title": "Guida di rilascio",
                                              "body": "Passi per il rilascio."}).json()
    assert doc["key"] == "DOC-1" and doc["status"] == "draft"
    for body, err in (({"kind": "memo", "title": "x"}, "docs.bad_kind"),
                      ({"kind": "doc", "title": " "}, "docs.bad_title"),
                      ({"kind": "doc", "title": "x", "status": "accepted"}, "docs.bad_status"),
                      ({"kind": "doc", "title": "x", "supersedes": d1["id"]}, "docs.bad_supersedes"),
                      ({"kind": "decision", "title": "x", "supersedes": doc["id"]}, "docs.bad_supersedes"),
                      ({"kind": "doc", "title": "x", "body": "é" * 140000}, "docs.bad_body")):
        rr = c.post(base, headers=H("bob"), json=body)
        assert rr.status_code == 422 and code(rr) == err, (body, rr.status_code, code(rr))

    # an accepted decision that supersedes another marks it superseded
    d3 = c.post(base, headers=H("bob"), json={"kind": "decision", "title": "Webhook facoltativi",
                                             "status": "accepted", "supersedes": d2["id"]}).json()
    assert c.get(f"{base}/{d2['id']}", headers=H("bob")).json()["status"] == "superseded"
    assert d3["supersedes"] == d2["id"]

    # list without bodies, filters, search
    lst = c.get(base, headers=H("bob"), params={"kind": "decision"}).json()
    assert sorted(x["key"] for x in lst["docs"]) == ["ADR-1", "ADR-2", "ADR-3"] and lst["can_write"]
    assert lst["docs"][-1]["key"] == "ADR-1"                     # newest activity first
    assert all("body" not in x and "excerpt" in x for x in lst["docs"])
    assert [x["key"] for x in c.get(base, headers=H("bob"), params={"status": "superseded"}).json()["docs"]] \
        == ["ADR-2"]
    assert [x["key"] for x in c.get(base, headers=H("bob"), params={"q": "rilascio"}).json()["docs"]] \
        == ["DOC-1"]

    # versions
    url = f"{base}/{d1['id']}"
    r = c.patch(url, headers=H("bob"), json={"status": "accepted"})
    assert r.status_code == 428 and code(r) == "docs.version_required"
    r = c.patch(url, headers=H("bob"), json={"status": "accepted", "version": 1})
    assert r.status_code == 200 and r.json()["status"] == "accepted" and r.json()["version"] == 2
    r = c.patch(url, headers={**H("bob"), "If-Match": '"1"'}, json={"title": "Postgres"})
    assert r.status_code == 409 and code(r) == "docs.conflict"
    assert c.patch(url, headers=H("bob"), json={"status": "draft", "version": 2}).status_code == 422

    # another project's document is not found through this one; another space not at all
    assert c.get(f"/v1/spaces/{sid}/projects/{gamma}/docs/{d1['id']}", headers=H("bob")).status_code == 404
    r = c.get(base, headers=H("carol"))
    assert r.status_code == 404 and code(r) == "space.not_found"
    r = c.get(f"/v1/spaces/{w['ws2']}/projects/{acme}/docs", headers=H("bob"))
    assert r.status_code == 404 and code(r) == "project.not_found"
    r = c.get(base, headers=H("bob", bound=w["ws2"]))
    assert r.status_code == 403 and code(r) == "space.token_bound"
    # the personal space has project documents too (fence-removal plan): its owner only
    pp = c.post("/v1/spaces/personal:bob/projects", headers=H("bob"), json={"name": "Orto Docs"}).json()
    r = c.post(f"/v1/spaces/personal:bob/projects/{pp['id']}/docs", headers=H("bob"),
               json={"kind": "doc", "title": "Beds"})
    assert r.status_code == 201, r.text
    pd = r.json()
    r = c.get(f"/v1/spaces/personal:bob/projects/{pp['id']}/docs", headers=H("bob"))
    assert r.status_code == 200 and pd["id"] in repr(r.json())
    assert c.get(f"/v1/spaces/{sid}/projects/{pp['id']}/docs", headers=H("bob")).status_code == 404
    for who in ("carol", "alice"):
        r = c.get(f"/v1/spaces/personal:bob/projects/{pp['id']}/docs", headers=H(who))
        assert r.status_code == 404 and code(r) == "space.not_found", who
    r = c.get("/v1/spaces/personal:bob/projects/x/docs", headers=H("bob"))
    assert r.status_code == 404 and code(r) == "project.not_found"

    # a project with documents is not deleted
    p = c.post(f"/v1/spaces/{sid}/projects", headers=H("bob"), json={"name": "Delta Docs"}).json()
    assert c.post(f"/v1/spaces/{sid}/projects/{p['id']}/docs", headers=H("bob"),
                  json={"kind": "doc", "title": "x"}).status_code == 201
    r = c.delete(f"/v1/spaces/{sid}/projects/{p['id']}", headers=H("bob"))
    assert r.status_code == 409 and code(r) == "project.has_docs"


def scenario_docs_project_scoped(c: TestClient, w: Mapping[str, Any]) -> None:
    """erin: member in Acme, read-only in Beta, nothing in Gamma."""
    sid, acme, beta, gamma = w["ws"], w["Acme Care"], w["Beta Shop"], w["Gamma"]
    r = c.post(f"/v1/spaces/{sid}/members", headers=H("bob"),
               json={"user_id": "erin", "project_scope": "selected",
                     "projects": {acme: "member", beta: "guest_readonly"}})
    assert r.status_code in (201, 409), r.text
    if r.status_code == 409:
        c.patch(f"/v1/spaces/{sid}/members/erin", headers=H("bob"),
                json={"project_scope": "selected", "projects": {acme: "member", beta: "guest_readonly"}})
    bdoc = c.post(f"/v1/spaces/{sid}/projects/{beta}/docs", headers=H("bob"),
                  json={"kind": "doc", "title": "Beta"}).json()
    assert c.get(f"/v1/spaces/{sid}/projects/{beta}/docs/{bdoc['id']}", headers=H("erin")).status_code == 200
    r = c.post(f"/v1/spaces/{sid}/projects/{beta}/docs", headers=H("erin"), json={"kind": "doc", "title": "x"})
    assert r.status_code == 403
    assert c.get(f"/v1/spaces/{sid}/projects/{gamma}/docs", headers=H("erin")).status_code == 404
    mine = c.post(f"/v1/spaces/{sid}/projects/{acme}/docs", headers=H("erin"),
                  json={"kind": "doc", "title": "Di erin"}).json()
    other = c.post(f"/v1/spaces/{sid}/projects/{acme}/docs", headers=H("bob"),
                   json={"kind": "doc", "title": "Di bob"}).json()
    assert c.delete(f"/v1/spaces/{sid}/projects/{acme}/docs/{other['id']}", headers=H("erin")).status_code == 403
    assert c.delete(f"/v1/spaces/{sid}/projects/{acme}/docs/{mine['id']}", headers=H("erin")).status_code == 200
    assert c.delete(f"/v1/spaces/{sid}/projects/{acme}/docs/{other['id']}", headers=H("bob")).status_code == 200


def scenario_attachments(c: TestClient, w: Mapping[str, Any]) -> None:
    """Metadata through brain-assist's door only; read with the ticket; delete by
    the uploader or owner/admin; never through another space."""
    sid = w["ws"]
    t = _new(c, sid, w["Acme Care"], title="Con allegato")
    url = f"/v1/internal/spaces/{sid}/tickets/{t['id']}/attachments"
    body = {"id": ta_id(1), "name": "screenshot.png", "mime": "image/png", "size": 1234, "sha256": SHA}
    # public door: no POST
    assert c.post(f"/v1/spaces/{sid}/tickets/{t['id']}/attachments", headers=H("bob"),
                  json=body).status_code in (404, 405)
    r = c.post(url, headers=SVC, params={"as_user": "bob"}, json=body)
    assert r.status_code == 201, r.text
    assert r.json()["uploaded_by"] == "bob"
    for bad in ({**body, "id": "nope"}, {**body, "id": ta_id(2), "sha256": "x"}):
        rr = c.post(url, headers=SVC, params={"as_user": "bob"}, json=bad)
        assert rr.status_code == 422, bad
    got = c.get(f"/v1/spaces/{sid}/tickets/{t['id']}", headers=H("bob")).json()
    assert [a["id"] for a in got["attachments"]] == [ta_id(1)]
    assert c.get(f"/v1/spaces/{sid}/attachments/{ta_id(1)}", headers=H("bob")).json()["ticket_id"] == t["id"]
    # another space, a non-member: not found
    assert c.get(f"/v1/spaces/{w['ws2']}/attachments/{ta_id(1)}", headers=H("bob")).status_code == 404
    assert c.get(f"/v1/spaces/{sid}/attachments/{ta_id(1)}", headers=H("carol")).status_code == 404
    evs = [e["kind"] for e in c.get(f"/v1/spaces/{sid}/tickets/{t['id']}/events", headers=H("bob")).json()["events"]]
    assert "attach" in evs
    assert "screenshot" not in repr(c.get(f"/v1/spaces/{sid}/tickets/{t['id']}/events", headers=H("bob")).json())
    # SPEC 64: the sweep asks which ids still exist (service only, ids only)
    r = c.post("/v1/internal/tickets/attachments/known", headers=SVC,
               json={"ids": [ta_id(1), ta_id(9), "../etc/passwd"]})
    assert r.status_code == 200 and r.json() == {"known": [ta_id(1)]}
    assert c.post("/v1/internal/tickets/attachments/known", headers=H("bob"),
                  json={"ids": [ta_id(1)]}).status_code == 403
    r = c.delete(f"/v1/internal/spaces/{sid}/attachments/{ta_id(1)}", headers=SVC, params={"as_user": "bob"})
    assert r.status_code == 200
    assert c.get(f"/v1/spaces/{sid}/attachments/{ta_id(1)}", headers=H("bob")).status_code == 404
    assert c.post("/v1/internal/tickets/attachments/known", headers=SVC,
                  json={"ids": [ta_id(1)]}).json() == {"known": []}


def scenario_hub_reads(c: TestClient, w: Mapping[str, Any], memories_scope: str) -> None:
    """The hub's reads: the project's memories and the recent activity."""
    sid, acme = w["ws"], w["Acme Care"]
    r = c.get(f"/v1/internal/spaces/{sid}/projects/{acme}/memories", headers=SVC, params={"as_user": "bob"})
    assert r.status_code == 200, r.text
    assert [m["memory"] for m in r.json()["memories"]] == ["deciso il rilascio di venerdì"]
    t = _new(c, sid, acme, title="Attività recente")
    feed = c.get(f"/v1/spaces/{sid}/tickets/feed", headers=H("bob"),
                 params={"project": acme, "latest": 3}).json()["events"]
    assert len(feed) <= 3 and feed[-1]["ticket_id"] == t["id"]
    assert all(e["project_id"] == acme for e in feed)
    r = c.get(f"/v1/spaces/{sid}/tickets/feed", headers=H("bob"), params={"project": "pr_nope", "latest": 3})
    assert r.status_code == 404


def project_memories(scope: str) -> Dict[str, List[Dict[str, Any]]]:
    return {scope: [{"id": "m1", "memory": "deciso il rilascio di venerdì",
                     "metadata": {"project": "acme-care"}},
                    {"id": "m2", "memory": "altro progetto", "metadata": {"project": "gamma"}},
                    {"id": "m3", "memory": "senza progetto", "metadata": {}}]}
