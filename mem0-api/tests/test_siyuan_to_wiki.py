# SPDX-License-Identifier: AGPL-3.0-only
"""scripts/siyuan_to_wiki.py (SPEC §806.10, W8): the converter, the layout, the gates, and the whole import against the
real wiki router with an in-memory vault. SiYuan is a fake that only knows the read-only endpoints. Synthetic data only."""
from __future__ import annotations

import importlib.util
import io
import json
import os
import urllib.error
import urllib.parse
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, Header
from fastapi.testclient import TestClient

from wikilib.access import AllowAll
from wikilib.index import MemoryWikiIndex
from wikilib.routes import make_router
from wikilib.service import WikiService
from wikilib.vault import MemVault

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
spec = importlib.util.spec_from_file_location("siyuan_to_wiki", os.path.join(ROOT, "scripts", "siyuan_to_wiki.py"))
S = importlib.util.module_from_spec(spec)
spec.loader.exec_module(S)

BOX = "20260101000000-abcdefg"


def sid(n: int) -> str:
    return f"2026010100{n:04d}-{'a' * 6}{n % 10}"


A, B, C, D, E = (sid(i) for i in range(1, 6))


def doc(i, path, title, hpath, created="20260102030405", updated="20260102030405", **kw):
    return dict(id=i, box=BOX, path=path, content=title, hpath=hpath, created=created, updated=updated,
                alias="", tag="", ial="", **kw)


DOCS = [
    doc(A, f"/{A}.sy", "Alpha", "/Alpha"),
    doc(B, f"/{A}/{B}.sy", "Beta", "/Alpha/Beta"),
    doc(C, f"/{A}/{B}/{C}.sy", "Gamma", "/Alpha/Beta/Gamma"),
    doc(D, f"/{A}/{D}.sy", "Beta", "/Alpha/Beta"),          # a repeated title on purpose
    doc(E, f"/{E}.sy", "Epsilon", "/Epsilon", updated="20260103030405"),
]
ORDER = {"/": [A, E], f"/{A}": [D, B], f"/{A}/{B}": [C]}


def export(i, title, body):
    return f"---\ntitle: {title}\ndate: 2026-01-02T03:04:05+08:00\nlastmod: 2026-01-02T03:04:05+08:00\n---\n\n# {title}\n\n{body}"


class FakeSiYuan:
    """The urlopen of SiYuan: answers only the endpoints the importer may use; records every path called."""

    def __init__(self):
        self.calls, self.docs = [], [dict(d) for d in DOCS]
        self.md = {
            A: f"See (({B} \"the beta\")) and [gamma](siyuan://blocks/{C}) and ![pic](assets/image-1.png).\n\n```\n![x](assets/not-touched.png)\n```\n",
            B: "Beta body\u200b `code`\u200b\n{: id=\"x\"}\n",
            C: "![deep](assets/image-2.jpeg \"t\")\n\n[manual](assets/doc.pdf) and ![v](assets/clip.mp4)",
            D: "other beta",
            E: "plain",
        }

    def __call__(self, req, timeout=0):
        path = req.full_url.split("6806")[-1] if "6806" in req.full_url else urllib.parse.urlparse(req.full_url).path
        self.calls.append(path)
        body = json.loads(req.data or b"{}")
        if path == "/api/notebook/lsNotebooks":
            data = {"notebooks": [{"id": BOX, "name": "Notes", "closed": False}]}
        elif path == "/api/query/sql":
            stmt = body["stmt"]
            if "root_id" in stmt:
                data = [{"root_id": A}] if "z" in stmt else []
            else:
                off = int(stmt.rsplit("OFFSET", 1)[1])
                data = self.docs[off:off + 500]
        elif path == "/api/filetree/listDocsByPath":
            data = {"files": [{"id": i} for i in ORDER.get(body["path"].replace(".sy", ""), [])]}
            if body["path"] not in ("/",):
                data = {"files": [{"id": i} for i in ORDER.get(body["path"], [])]}
        elif path == "/api/export/exportMdContent":
            t = next(d["content"] for d in self.docs if d["id"] == body["id"])
            data = {"content": export(body["id"], t, self.md[body["id"]])}
        else:
            raise AssertionError(f"unexpected SiYuan call {path}")
        return io.BytesIO(json.dumps({"code": 0, "msg": "", "data": data}).encode())


@pytest.fixture
def assets(tmp_path):
    d = tmp_path / "assets"
    d.mkdir()
    (d / "image-1.png").write_bytes(b"\x89PNG\r\n\x1a\nfake1")
    (d / "image-2.jpeg").write_bytes(b"\xff\xd8\xfffake2")
    (d / "doc.pdf").write_bytes(b"%PDF-fake")
    (d / "clip.mp4").write_bytes(b"video")
    (d / "not-touched.png").write_bytes(b"x")
    return str(d)


def actor(x_user: str = Header("alice")):
    return SimpleNamespace(user_id=x_user, scopes=[x_user], write_scopes=None)


class Opener:
    """urlopen -> the wiki TestClient (public mount: the script talks to /v1/internal/wiki in production, same handlers)."""

    def __init__(self, c):
        self.c = c

    def __call__(self, req, timeout=0):
        u = urllib.parse.urlparse(req.full_url)
        q = dict(urllib.parse.parse_qsl(u.query))
        path = u.path.replace("/v1/internal/wiki", "/v1/wiki")
        hdr = {k: v for k, v in req.header_items()}
        hdr["X-User"] = q.pop("as_user")
        r = self.c.request(req.get_method(), path, params=q, content=req.data, headers=hdr)
        if r.status_code >= 400:
            raise urllib.error.HTTPError(req.full_url, r.status_code, "x", {}, io.BytesIO(r.content))
        return SimpleNamespace(status=r.status_code, read=lambda: r.content)


@pytest.fixture
def env(tmp_path, assets):
    svc = WikiService(MemVault(), MemoryWikiIndex(), AllowAll({"alice": ["personal:alice", "shared:fam"]}), lambda: 1_800_000_000)
    app = FastAPI()
    app.include_router(make_router(get_service=lambda: svc, any_actor=actor, enabled=lambda: True))
    client = TestClient(app)
    fake = FakeSiYuan()
    sy = S.SiYuan("http://x:6806", "t", assets, opener=fake)
    wiki = S.WikiApi("http://x/v1/internal/wiki", "t", "alice", opener=Opener(client))

    def importer(apply=True, **kw):
        return S.Importer(sy, wiki, apply=apply, state_dir=str(tmp_path / "state"), log=lambda s: None, sleep=lambda s: None, **kw)

    return SimpleNamespace(svc=svc, client=client, fake=fake, sy=sy, wiki=wiki, importer=importer, tmp=tmp_path)


NB = {"id": BOX, "name": "Notes"}
TARGET = ("personal:alice", "notes", "custom")


# ── pure pieces ───────────────────────────────────────────────────────────────

def test_time_and_ulid_are_stable_and_valid():
    assert S.parse_sy_time("20260817054253") == "2026-08-17T05:42:53" and S.parse_sy_time("x") == ""
    a = S.det_ulid(A, "2026-01-02T03:04:05", BOX)
    assert S.ULID_RE.match(a) and a == S.det_ulid(A, "2026-01-02T03:04:05", BOX) and a != S.det_ulid(B, "2026-01-02T03:04:05", BOX)
    assert a < S.det_ulid(A, "2026-02-02T03:04:05", BOX)             # time-ordered, like any ULID


def conv(md, title="T", page_dir="", ok=lambda n: True, refs=None):
    refs = refs or {}
    return S.convert_markdown(md, title, page_dir=page_dir, resolve_ref=lambda b: refs.get(b), asset_ok=ok)


def test_convert_strips_export_noise():
    body, f = conv(export("x", "T", "Hello\u200b `c`\u200b  \n{: id=\"1\" updated=\"2\"}\ntext {: id=\"2\"}"))
    assert body == "Hello `c`  \ntext\n" and f["h1_dropped"]
    body, f = conv(export("x", "T", "# Not the title\n"))
    assert body.startswith("# Not the title")


def test_convert_images_are_relative_to_the_page_and_code_is_untouched():
    md = "![a](assets/p%201.png \"cap\")\n\n```\n![z](assets/q.png)\n```\n\n`![i](assets/r.png)` ![ok](assets/s.PNG)\n"
    body, f = conv(md, page_dir="a/b", ok=lambda n: True)
    assert "![a](../../_assets/siyuan/p%201.png \"cap\")" in body
    assert "![z](assets/q.png)" in body and "`![i](assets/r.png)`" in body
    assert "![ok](../../_assets/siyuan/s.PNG)" in body and f["assets"] == ["p 1.png", "s.PNG"]
    body, f = conv("![v](assets/c.mp4) [d](assets/d.pdf) ![m](assets/missing.png)", ok=lambda n: n != "missing.png")
    assert f["bad_assets"] == ["c.mp4", "missing.png"] and "(assets/c.mp4)" in body and "_assets/siyuan/d.pdf" in body


def test_convert_block_refs_use_the_id_form_or_fall_back_to_text():
    ulid = "01ARZ3NDEKTSV4RRFFQ69G5FAV"
    refs = {A: (ulid, "Alpha")}
    body, f = conv(f"see (({A} \"the link\")) and [x](siyuan://blocks/{A}) and (({B} 'gone'))", refs=refs)
    assert f"[[id:{ulid}|the link]]" in body and f"[[id:{ulid}|x]]" in body and "gone" in body and "((" not in body
    assert f["refs"] == 3 and f["broken_refs"] == [B]


def test_layout_parent_folders_unique_slugs_order():
    nodes = S.build_nodes([dict(d) for d in DOCS], {})
    order = {A: 1, E: 2, D: 1, B: 2, C: 1}
    for i, n in nodes.items():
        n["order"] = order[i]
    for n in nodes.values():
        n["children"].sort(key=lambda c: nodes[c]["order"])
    p = S.layout(nodes, list(nodes))
    assert p[A] == "alpha/_index.md" and p[B] == "alpha/beta-2/_index.md" and p[D] == "alpha/beta.md"
    assert p[C] == "alpha/beta-2/gamma.md" and p[E] == "epsilon.md"
    assert S.split_reference_roots(nodes, 3) == [A] and S.split_reference_roots(nodes, 10, (E,)) == [E]
    assert S.split_reference_roots(nodes) == [] and S.bulk_roots(nodes, 3) == [A] and S.bulk_roots(nodes, 4) == []


def test_gate_windows_and_limits():
    import datetime as dt
    def d(h, m):
        return dt.datetime(2026, 12, 2, h, m)

    assert S.in_night_window(d(22, 0)) and S.in_night_window(d(1, 59)) and S.in_night_window(d(5, 0)) and S.in_night_window(d(6, 29))
    assert not S.in_night_window(d(2, 20)) and not S.in_night_window(d(4, 29)) and not S.in_night_window(d(6, 30)) \
        and not S.in_night_window(d(14, 0)) and not S.in_night_window(d(21, 59))
    def ok(load, mem):
        return S.gate_ok(night=False, max_load=20, min_avail_gb=12, now=d(23, 0), sample=lambda: (load, mem))

    assert ok(5, 30)[0] and not ok(25, 30)[0] and not ok(5, 8)[0]
    assert not S.gate_ok(night=True, max_load=20, min_avail_gb=12, now=d(14, 0), sample=lambda: (1, 99))[0]


def test_zip_keeps_the_top_folder_of_a_single_folder_batch(env):
    z = S.zip_bytes([("only/one.md", b"x")])
    assert env.client.post("/v1/wiki/wikis", json={"space": "personal:alice", "slug": "z", "title": "Z"}, headers={"X-User": "alice"}).status_code == 201
    r = env.client.post("/v1/wiki/wikis/personal:alice/z/import", params={"dry_run": "false"}, content=z, headers={"X-User": "alice"})
    assert r.status_code == 200 and env.svc.list_pages(SimpleNamespace(user_id="alice", scopes=["alice"], write_scopes=None), "personal:alice", "z")[0]["path"] == "only/one.md"


def test_siyuan_client_refuses_anything_not_read_only():
    sy = S.SiYuan("http://x", "t", opener=lambda *a, **k: (_ for _ in ()).throw(AssertionError("must not be called")))
    for p in ("/api/block/updateBlock", "/api/filetree/removeDocByID", "/api/filetree/createDocWithMd", "/api/notebook/closeNotebook"):
        with pytest.raises(S.ImportError_):
            sy.call(p, {})
    assert "/api/query/sql" in S.READ_ONLY_ENDPOINTS and not any("update" in e.lower() or "remove" in e.lower() or "create" in e.lower()
                                                                   for e in S.READ_ONLY_ENDPOINTS)


# ── the whole import ──────────────────────────────────────────────────────────

ALICE = SimpleNamespace(user_id="alice", scopes=["alice"], write_scopes=None)


def pages(env, slug="notes"):
    return {p["props"]["source_id"]: p for p in env.svc.list_pages(ALICE, "personal:alice", slug)}


def test_dry_run_writes_nothing_and_reports(env):
    rep = env.importer(apply=False).run_notebook(NB, TARGET)
    w = rep["wikis"][0]
    assert w["new"] == 5 and w["assets"] == 3 and not w["wiki_created"]
    assert env.svc.list_wikis(ALICE) == [] and "/api/block/updateBlock" not in env.fake.calls
    assert all(c in S.READ_ONLY_ENDPOINTS for c in env.fake.calls)


def test_import_hierarchy_ids_dates_assets_and_idempotency(env):
    imp = env.importer()
    rep = imp.run_notebook(NB, TARGET)["wikis"][0]
    assert rep["new"] == 5 and rep["wiki_created"] and rep["bad_assets"] == ["Gamma: clip.mp4"] and not rep["errors"]
    got = pages(env)
    assert set(got) == {A, B, C, D, E}
    assert got[A]["id"] == S.det_ulid(A, "2026-01-02T03:04:05", BOX)               # deterministic ids
    assert got[A]["path"] == "alpha/_index.md" and got[C]["path"].startswith("alpha/beta-2/")
    assert got[A]["created"] and got[E]["props"]["source_updated"] == "2026-01-03T03:04:05"
    full = env.svc.get_page(ALICE, got[A]["id"])
    assert f"[[id:{got[B]['id']}|the beta]]" in full["body"] and f"[[id:{got[C]['id']}|gamma]]" in full["body"]
    assert "_assets/siyuan/image-1.png" in full["body"] and "![x](assets/not-touched.png)" in full["body"]
    assert env.svc.get_page(ALICE, got[B]["id"])["body"].strip() == "Beta body `code`"
    assert [o["resolved"] for o in env.svc.outgoing(ALICE, got[A]["id"])] == [True, True]
    assert env.client.get("/v1/wiki/wikis/personal:alice/notes/assets/siyuan/image-1.png", headers={"X-User": "alice"}).content == b"\x89PNG\r\n\x1a\nfake1"
    assert env.client.get("/v1/wiki/wikis/personal:alice/notes/assets/siyuan/doc.pdf", headers={"X-User": "alice"}).status_code == 200
    tree = env.svc.tree(ALICE, "personal:alice", "notes")
    top = [n["title"] for n in tree]
    assert top == ["Alpha", "Epsilon"]
    # a second run changes nothing
    again = env.importer().run_notebook(NB, TARGET)["wikis"][0]
    assert again["new"] == 0 and again["unchanged"] == 5 and again["updated"] == 0
    assert len(pages(env)) == 5 and not any(p["path"].startswith("imported-") for p in pages(env).values())


def test_rerun_updates_changed_pages_but_never_overwrites_an_ERI_edit(env):
    env.importer().run_notebook(NB, TARGET)
    got = pages(env)
    env.fake.docs[4]["updated"] = "20260105000000"                                 # E changed in SiYuan
    env.fake.md[E] = "plain, but newer"
    env.fake.docs[3]["updated"] = "20260105000000"                                 # D changed in SiYuan ...
    env.fake.md[D] = "other beta, newer"
    cur = env.svc.get_page(ALICE, got[D]["id"])                                    # ... and was edited in ERI meanwhile
    env.svc.update_page(ALICE, got[D]["id"], {"body": "edited in ERI\n"}, cur["etag"])
    rep = env.importer().run_notebook(NB, TARGET)["wikis"][0]
    assert rep["updated"] == 1 and rep["diverged"] == ["Beta"] and rep["new"] == 0
    assert "newer" in env.svc.get_page(ALICE, got[E]["id"])["body"]
    assert env.svc.get_page(ALICE, got[D]["id"])["body"].strip() == "edited in ERI"
    assert env.svc.get_page(ALICE, got[E]["id"])["props"]["source_updated"] == "2026-01-05T00:00:00"


def test_manual_goes_to_its_own_reference_wiki_excluded_from_the_graph(env):
    rep = env.importer().run_notebook(NB, TARGET, threshold=3)
    kinds = {w["slug"]: w["kind"] for w in rep["wikis"]}
    assert kinds == {"notes": "custom", "alpha": "reference"}
    ref = pages(env, "alpha")
    assert set(ref) == {A, B, C, D} and set(pages(env)) == {E}
    for p in ref.values():
        full = env.svc.get_page(ALICE, p["id"])
        assert full["graph_eligible"] is False and full["graph"] is False and full["props"]["import_kind"] == "manual"
        assert full["type"] == "reference"
    assert env.svc.get_page(ALICE, pages(env)[E]["id"])["graph_eligible"] is True


def test_big_folder_is_not_a_manual_but_stays_out_of_the_graph(env):
    """Parity with SPEC 808.4 rule 3 (a top-level folder above the threshold is kept out of the graph) without a reference wiki."""
    imp = env.importer()
    orig = imp.groups
    imp.groups = lambda nb, t, ex, th, bulk=3: orig(nb, t, ex, th, bulk)
    rep = imp.run_notebook(NB, TARGET)
    assert [w["slug"] for w in rep["wikis"]] == ["notes"]
    off = {i: env.svc.get_page(ALICE, p["id"]) for i, p in pages(env).items()}
    assert all(off[i]["graph_eligible"] is False and off[i]["type"] == "" for i in (A, B, C, D)) and off[E]["graph_eligible"] is True


def test_verify_and_rollback(env):
    imp = env.importer()
    imp.run_notebook(NB, TARGET, threshold=3)
    v = env.importer(apply=False).verify(NB, TARGET, threshold=3)
    assert [w["ok"] for w in v["wikis"]] == [True, True]
    ref = next(w for w in v["wikis"] if w["slug"] == "alpha")
    assert ref["found"] == 4 and not ref["missing"] and not ref["not_excluded"] and not ref["assets_missing"]
    assert ref["samples"] and ref["unresolved_links"] == []
    # a missing page and a missing asset are caught
    gone = pages(env, "alpha")[C]["id"]
    env.svc.delete_page(ALICE, gone)
    env.svc.purge_page(ALICE, gone)
    v = env.importer(apply=False).verify(NB, TARGET, threshold=3)
    assert next(w for w in v["wikis"] if w["slug"] == "alpha")["missing"] == ["Gamma"]
    # rollback by manifest (dry first)
    manifest = os.path.join(str(env.tmp / "state"), imp.run_id + ".json")
    assert json.load(open(manifest))["created"]
    assert env.importer(apply=False).rollback(manifest)["deleted"] == 5
    assert len(pages(env, "alpha")) == 3 or len(pages(env, "alpha")) == 4
    res = env.importer().rollback(manifest)
    assert res["deleted"] + res["missing"] == 5 and pages(env, "alpha") == {} and pages(env) == {}


def test_limit_makes_small_resumable_batches(env):
    r1 = env.importer().run_notebook(NB, TARGET, limit=2)["wikis"][0]
    assert r1["new"] == 2 and len(pages(env)) == 2
    r2 = env.importer().run_notebook(NB, TARGET, limit=2)["wikis"][0]
    assert r2["new"] == 2 and r2["unchanged"] == 2
    r3 = env.importer().run_notebook(NB, TARGET)["wikis"][0]
    assert r3["new"] == 1 and len(pages(env)) == 5


def test_gate_runs_before_each_batch(env):
    seen = []
    imp = env.importer(gate=lambda: seen.append(1))
    imp.run_notebook(NB, TARGET)
    assert len(seen) >= 2                                   # the image batch and the page batch


def test_map_option_parses_space_slug_and_kind():
    m = S.parse_map(["Casa=shared:family/casa:home", "Scratch=personal:alice/zz-x"])
    assert m["casa"] == ("shared:family", "casa", "home") and m["scratch"] == ("personal:alice", "zz-x", "custom")
    assert m["notes"][0] == "shared:household"                # the example defaults stay when --map adds more
    with pytest.raises(SystemExit):
        S.parse_map(["broken"])
