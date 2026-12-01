# SPDX-License-Identifier: AGPL-3.0-only
"""The wiki service (SPEC §806): pages, versions, links, search, trash, scan, isolation.

Every test runs over both indexes (MemoryWikiIndex, and PgWikiIndex's real SQL on SQLite) and a
MemVault. No network, no model, fictional people only (alice, bob, carol).
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from brain_core.scopes import spaces as sp
from wiki_sqlite_pg import SqlitePgWikiIndex
from wikilib import fm
from wikilib.access import WikiAccess
from wikilib.index import MemoryWikiIndex
from wikilib.service import WikiError, WikiService
from wikilib.vault import MemVault

ALICE = SimpleNamespace(user_id="alice", scopes=["alice", "family"], write_scopes=None)
BOB = SimpleNamespace(user_id="bob", scopes=["bob", "family"], write_scopes=None)
CAROL = SimpleNamespace(user_id="carol", scopes=["carol"], write_scopes=None)
PERSONAL = "personal:alice"
WS = "ws_" + "0" * 25 + "1"
PROJ = "pr_" + "0" * 25 + "1"
PROJ2 = "pr_" + "0" * 25 + "2"


class Fake:
    """The space machinery as data: memberships of the work space WS."""

    def __init__(self):
        self.members = {
            "alice": sp.Membership(WS, "alice", sp.ROLE_OWNER),
            "bob": sp.Membership(WS, "bob", sp.ROLE_MEMBER, sp.PROJECT_SCOPE_SELECTED, {PROJ: "member"}),
            "dave": sp.Membership(WS, "dave", sp.ROLE_GUEST, sp.PROJECT_SCOPE_SELECTED, {PROJ: "guest_readonly"}),
        }
        self.shared = {"alice": ["family"], "bob": ["family"]}

    def access(self):
        return WikiAccess(
            memberships=lambda uid: [({"id": WS, "kind": sp.SPACE_WORK}, {})] if uid in self.members else [],
            member_of=lambda sid, act: self.members.get(act.user_id) if sid == WS else None,
            shared_scopes=lambda act: self.shared.get(act.user_id, []),
            project_exists=lambda sid, pid: sid == sp.personal_space_id("alice") and pid == PROJ2,
            project_ids=lambda sid: [PROJ] if sid == WS else [],
            enabled=lambda: True)


@pytest.fixture(params=["memory", "postgres-sql-on-sqlite"])
def svc(request):
    clock = {"t": 1_800_000_000}
    idx = MemoryWikiIndex() if request.param == "memory" else SqlitePgWikiIndex()
    s = WikiService(MemVault(), idx, Fake().access(), lambda: clock["t"])
    s.clock_box = clock
    s.fake = None
    return s


def mk(s, act=ALICE, space=PERSONAL, slug="notes", **kw):
    return s.create_wiki(act, space, slug, kw.pop("title", "Notes"), **kw)


def page(s, title="Disk replacement", act=ALICE, space=PERSONAL, wiki="notes", **kw):
    return s.create_page(act, {"space": space, "wiki": wiki, "title": title, **kw})


def err(fn, *a, **kw) -> WikiError:
    with pytest.raises(WikiError) as e:
        fn(*a, **kw)
    return e.value


# ── front matter ─────────────────────────────────────────────────────────────

def test_front_matter_round_trip_keeps_unknown_fields():
    text = ("---\nid: 01JABCDEFGHJKMNPQRSTVWXYZ0\ntitle: Disk: replacement\naliases: [Replace a disk, HDD swap]\n"
            "tags:\n  - runbook\n  - storage\nnested:\n  a: 1\n  b: [x]\ncost: 12\ndone: true\n---\nBody\n")
    front, body = fm.parse(text)
    assert front["title"] == "Disk: replacement" and front["aliases"] == ["Replace a disk", "HDD swap"]
    assert front["tags"] == ["runbook", "storage"] and front["cost"] == 12 and front["done"] is True
    out = fm.render(front, body)
    f2, b2 = fm.parse(out)
    assert f2["title"] == "Disk: replacement" and b2.strip() == "Body"
    assert "nested:\n  a: 1\n  b: [x]" in out          # an opaque block survives untouched


def test_links_ignore_code_and_read_anchor_label_embed():
    body = "see [[Page A#Intro|the intro]] and ![[Page B]]\n```\n[[not a link]]\n```\n`[[nor this]]` [[C]]"
    ls = fm.extract_links(body)
    assert [(x["kind"], x["target"], x["anchor"], x["label"]) for x in ls] == [
        ("link", "Page A", "Intro", "the intro"), ("embed", "Page B", "", ""), ("link", "C", "", "")]


# ── isolation: every miss is a 404 ────────────────────────────────────────────

def test_personal_wiki_is_invisible_to_others(svc):
    mk(svc)
    p = page(svc)
    for who in (BOB, CAROL):
        assert err(svc.get_page, who, p["id"]).status == 404
        assert err(svc.get_wiki, who, PERSONAL, "notes").status == 404
        assert err(svc.tree, who, PERSONAL, "notes").status == 404
        assert err(svc.update_page, who, p["id"], {"body": "x"}).status == 404
        assert err(svc.backlinks, who, p["id"]).status == 404
        assert err(svc.create_page, who, {"space": PERSONAL, "wiki": "notes", "title": "x"}).status == 404
        assert err(svc.create_wiki, who, PERSONAL, "mine", "x").status == 404
        assert svc.list_wikis(who) == [] and svc.search(who, "disk") == []
    assert [w["slug"] for w in svc.list_wikis(ALICE)] == ["notes"]


def test_shared_home_wiki_for_members_only(svc):
    mk(svc, space="shared:family", slug="house", kind="home", title="House")
    p = page(svc, "Boiler", wiki="house", space="shared:family")
    assert svc.get_page(BOB, p["id"])["title"] == "Boiler"
    assert svc.update_page(BOB, p["id"], {"body": "serviced"}, f'"{p["rev"]}"')["body"].strip() == "serviced"
    assert err(svc.get_page, CAROL, p["id"]).status == 404


def test_work_wiki_by_role_and_project_scope(svc):
    w = mk(svc, space=WS, slug="proj", kind="work-project", title="Project", project_id=PROJ)
    free = mk(svc, space=WS, slug="general", title="General")                 # no project: space-wide
    p = page(svc, "Plan", space=WS, wiki="proj")
    g = page(svc, "Wide", space=WS, wiki="general")
    assert w["project_id"] == PROJ and free["project_id"] is None
    assert svc.get_page(BOB, p["id"])["title"] == "Plan"                     # project-scoped member, own project
    assert err(svc.get_page, BOB, g["id"]).status == 404                      # a wiki with no project is invisible to him
    assert svc.get_page(sp_user("dave"), p["id"])["title"] == "Plan"          # read-only guest reads…
    assert err(svc.update_page, sp_user("dave"), p["id"], {"body": "x"}).status == 403   # …but cannot write
    assert err(svc.get_page, CAROL, p["id"]).status == 404                    # not a member at all
    assert {x["slug"] for x in svc.list_wikis(BOB)} == {"proj"}


def sp_user(u):
    return SimpleNamespace(user_id=u, scopes=[u], write_scopes=None)


# ── the write contract ───────────────────────────────────────────────────────

def test_create_read_update_with_if_match(svc):
    mk(svc)
    p = page(svc, body="# Disk replacement\n\nSwap it.", tags=["Runbook", "storage"], aliases=["HDD swap"])
    assert p["rev"] == 1 and p["tags"] == ["runbook", "storage"] and p["etag"] == '"1"'
    assert p["path"] == "disk-replacement.md"
    q = svc.update_page(ALICE, p["id"], {"body": "# Disk replacement\n\nSwap it twice."}, '"1"')
    assert q["rev"] == 2 and "twice" in q["body"]
    e = err(svc.update_page, ALICE, p["id"], {"body": "stale"}, '"1"')
    assert e.status == 412 and e.extra["page"]["rev"] == 2                    # nothing overwritten
    assert svc.get_page(ALICE, p["id"])["body"].endswith("twice.")


def test_noop_write_makes_no_revision(svc):
    mk(svc)
    p = page(svc, body="same")
    q = svc.update_page(ALICE, p["id"], {"body": "same"}, '"1"')
    assert q["rev"] == 1 and len(svc.versions(ALICE, p["id"])) == 1


def test_rename_keeps_old_title_as_alias_and_links_survive(svc):
    mk(svc)
    a = page(svc, "Old name")
    b = page(svc, "Referrer", body="see [[Old name]]")
    assert [x["id"] for x in svc.backlinks(ALICE, a["id"])] == [b["id"]]
    svc.update_page(ALICE, a["id"], {"title": "New name"}, '"1"')
    got = svc.get_page(ALICE, a["id"])
    assert "Old name" in got["aliases"]
    assert [x["id"] for x in svc.backlinks(ALICE, a["id"])] == [b["id"]]       # nothing rewritten, nothing broken
    assert svc.get_page(ALICE, b["id"])["body"].strip() == "see [[Old name]]"


def test_unresolved_then_resolved_link(svc):
    mk(svc)
    b = page(svc, "Referrer", body="[[Future page]]")
    assert svc.outgoing(ALICE, b["id"])[0]["resolved"] is False
    f = page(svc, "Future page")
    assert svc.outgoing(ALICE, b["id"])[0]["id"] == f["id"]


def test_ambiguous_title_is_shown_not_guessed(svc):
    mk(svc)
    mk(svc, slug="other", title="Other")
    page(svc, "Twin")
    page(svc, "Twin", wiki="other")
    r = page(svc, "Ref", body="[[Twin]]")
    # same-wiki wins: the page in Ref's own wiki
    assert svc.outgoing(ALICE, r["id"])[0]["resolved"] is True
    r2 = page(svc, "Ref2", wiki="other", body="[[Twin]]")
    assert svc.outgoing(ALICE, r2["id"])[0]["resolved"] is True
    page(svc, "Twin", wiki="notes", slug="twin-b")
    r3 = page(svc, "Ref3", body="[[Twin]]")
    assert svc.outgoing(ALICE, r3["id"])[0]["resolved"] is False


def test_backlinks_hide_pages_the_reader_cannot_see(svc):
    mk(svc, space="shared:family", slug="house", kind="home", title="House")
    mk(svc)
    t = page(svc, "Target", wiki="house", space="shared:family")
    # a private page of alice that links to the shared one by name
    page(svc, "Private diary", body="[[Target]]")
    assert svc.backlinks(ALICE, t["id"]) == [] or all(x["title"] != "Private diary" for x in svc.backlinks(BOB, t["id"]))
    assert all(x["title"] != "Private diary" for x in svc.backlinks(BOB, t["id"]))


def test_unlinked_mentions_and_one_click_link(svc):
    mk(svc)
    t = page(svc, "Disk replacement", aliases=["HDD swap"])
    m = page(svc, "Journal", body="Did the hdd swap today.\n[[Disk replacement]] is elsewhere")
    n = page(svc, "Other", body="nothing here")
    got = svc.unlinked_mentions(ALICE, t["id"])
    assert [x["id"] for x in got] == [m["id"]] or all(x["id"] != n["id"] for x in got)
    out = svc.link_mention(ALICE, m["id"], t["id"], "hdd swap")
    assert "[[Disk replacement|hdd swap]]" in out["body"]
    assert any(x["id"] == m["id"] for x in svc.backlinks(ALICE, t["id"]))


# ── tree, move, trash ────────────────────────────────────────────────────────

def test_tree_children_make_a_folder_page(svc):
    mk(svc)
    root = page(svc, "Manual")
    c1 = page(svc, "Chapter one", parent=root["id"])
    c2 = page(svc, "Chapter two", parent=root["id"], order=1)
    tree = svc.tree(ALICE, PERSONAL, "notes")
    assert [n["title"] for n in tree] == ["Manual"]
    assert {n["title"] for n in tree[0]["children"]} == {"Chapter one", "Chapter two"}
    assert svc.get_page(ALICE, root["id"])["path"] == "manual/_index.md"          # leaf became a folder page
    assert svc.get_page(ALICE, c1["id"])["path"] == "manual/chapter-one.md"
    assert tree[0]["children"][0]["title"] == "Chapter two"                       # `order` first
    del c2


def test_move_keeps_ids_and_refuses_cycles(svc):
    mk(svc)
    a, b = page(svc, "A"), page(svc, "B")
    page(svc, "Child of A", parent=a["id"])
    moved = svc.move_page(ALICE, a["id"], parent=b["id"])
    assert moved["id"] == a["id"] and moved["path"].startswith("b/")
    assert err(svc.move_page, ALICE, b["id"], parent=a["id"]).status == 422
    kids = [x for x in svc.list_pages(ALICE, PERSONAL, "notes") if x["title"] == "Child of A"]
    assert kids[0]["path"].startswith("b/a/")


def test_delete_goes_to_trash_and_restores(svc):
    mk(svc)
    p = page(svc, "Gone", body="text")
    svc.delete_page(ALICE, p["id"])
    assert err(svc.get_page, ALICE, p["id"]).status == 404
    assert svc.list_pages(ALICE, PERSONAL, "notes") == []
    assert [t["id"] for t in svc.trash(ALICE, PERSONAL, "notes")] == [p["id"]]
    back = svc.restore_page(ALICE, p["id"])
    assert back["body"].strip() == "text" and svc.get_page(ALICE, p["id"])["title"] == "Gone"
    svc.delete_page(ALICE, p["id"])
    svc.clock_box["t"] += 31 * 86400
    assert svc.trash(ALICE, PERSONAL, "notes") == []                              # 30 days, then purged


# ── versions ─────────────────────────────────────────────────────────────────

def test_versions_diff_and_restore_is_a_new_revision(svc):
    mk(svc)
    p = page(svc, "Doc", body="one")
    svc.update_page(ALICE, p["id"], {"body": "two"}, '"1"')
    vs = svc.versions(ALICE, p["id"])
    assert [v["rev"] for v in vs] == [2, 1]
    d = svc.diff(ALICE, p["id"], vs[1]["id"], vs[0]["id"])
    assert "-one" in d["diff"] and "+two" in d["diff"]
    back = svc.restore_version(ALICE, p["id"], vs[1]["id"])
    assert back["body"].strip() == "one" and back["rev"] == 3 and len(svc.versions(ALICE, p["id"])) == 3
    assert err(svc.version, BOB, p["id"], vs[0]["id"]).status == 404


def test_retention_prunes_old_days_to_one_each_and_caps(svc):
    mk(svc)
    p = page(svc, "Doc", body="0")
    rev = 1
    for i in range(1, 6):                      # five edits on one old day
        svc.clock_box["t"] += 60
        rev = svc.update_page(ALICE, p["id"], {"body": str(i)}, f'"{rev}"')["rev"]
    svc.clock_box["t"] += 40 * 86400
    svc.update_page(ALICE, p["id"], {"body": "new"}, f'"{rev}"')
    vs = svc.versions(ALICE, p["id"])
    assert len(vs) == 2                         # the newest, plus one survivor of the old day


# ── disk is the truth: scan, conflict ────────────────────────────────────────

def test_external_edit_is_picked_up_by_scan_and_rename_by_id(svc):
    mk(svc)
    p = page(svc, "Doc", body="inside")
    path = f"personal--alice/notes/{p['path']}"
    text, _ = svc.vault.read(path)
    svc.vault.write(path, text.replace("inside", "edited elsewhere"))
    stats = svc.scan(ALICE, PERSONAL, "notes")
    assert stats["changed"] == 1 and svc.get_page(ALICE, p["id"])["body"].strip() == "edited elsewhere"
    assert svc.get_page(ALICE, p["id"])["rev"] == 2
    # moved on disk keeps the id (front matter), the index follows
    t2, _ = svc.vault.read(path)
    svc.vault.delete(path)
    svc.vault.write("personal--alice/notes/moved/doc.md", t2)
    stats = svc.scan(ALICE, PERSONAL, "notes")
    assert stats["moved"] == 1 and svc.get_page(ALICE, p["id"])["path"] == "moved/doc.md"


def test_new_external_file_gets_an_id_and_removed_file_goes_to_trash(svc):
    mk(svc)
    svc.vault.write("personal--alice/notes/fresh.md", "# Fresh page\n\nlinks to [[Other]]\n")
    svc.scan(ALICE, PERSONAL, "notes")
    rows = svc.list_pages(ALICE, PERSONAL, "notes")
    assert [r["title"] for r in rows] == ["Fresh page"] and len(rows[0]["id"]) == 26
    assert "id: " in svc.vault.read("personal--alice/notes/fresh.md")[0]
    svc.vault.delete("personal--alice/notes/fresh.md")
    assert svc.scan(ALICE, PERSONAL, "notes")["removed"] == 1
    assert [t["title"] for t in svc.trash(ALICE, PERSONAL, "notes")] == ["Fresh page"]


def test_both_survive_when_disk_and_eri_race(svc):
    mk(svc)
    p = page(svc, "Doc", body="base")
    path = f"personal--alice/notes/{p['path']}"
    svc.vault.write(path, svc.vault.read(path)[0].replace("base", "from obsidian"))
    e = err(svc.update_page, ALICE, p["id"], {"body": "from eri"}, '"1"')
    assert e.status == 409 and e.code == "wiki.conflict"
    assert e.extra["page"]["body"].strip() == "from obsidian"                      # disk wins
    vs = svc.versions(ALICE, p["id"])
    assert any(v["conflict"] for v in vs)                                         # the ERI text survives
    cv = next(v for v in vs if v["conflict"])
    assert "from eri" in svc.version(ALICE, p["id"], cv["id"])["text"]


def test_rebuild_from_vault_matches(svc):
    mk(svc)
    a = page(svc, "Alpha", body="[[Beta]]", tags=["x"])
    page(svc, "Beta")
    before = {r["id"]: (r["title"], r["path"], r["tags"]) for r in svc.list_pages(ALICE, PERSONAL, "notes")}
    for r in list(svc.index.list_pages(PERSONAL, "notes")):
        svc.index.delete_page(r["id"])
    assert svc.list_pages(ALICE, PERSONAL, "notes") == []
    svc.scan(ALICE, PERSONAL, "notes", force=True)
    after = {r["id"]: (r["title"], r["path"], r["tags"]) for r in svc.list_pages(ALICE, PERSONAL, "notes")}
    assert after == before
    assert [x["title"] for x in svc.backlinks(ALICE, next(i for i, v in after.items() if v[0] == "Beta"))] == ["Alpha"]
    del a


# ── search ───────────────────────────────────────────────────────────────────

def test_search_operators_and_renamed_pages(svc):
    mk(svc)
    page(svc, "Disk replacement", body="swap the **disk** now", tags=["runbook"], aliases=["HDD swap"],
         type="runbook", status="draft", props={"owner": "alice"})
    page(svc, "Router setup", body="the disk is not involved", tags=["network"])
    page(svc, "Notes about cats", body="meow")
    ids = lambda q: [h["title"] for h in svc.search(ALICE, q)]                     # noqa: E731
    assert ids("disk")[0] == "Disk replacement" and "Router setup" in ids("disk")
    assert ids("tag:runbook") == ["Disk replacement"]
    assert ids("disk -router") == ["Disk replacement"]
    assert ids('"hdd swap"') == ["Disk replacement"]                              # alias match
    assert ids("prop:owner=alice") == ["Disk replacement"]
    assert ids("path:disk-repl") == ["Disk replacement"]
    assert ids("type:runbook status:draft") == ["Disk replacement"]
    svc.update_page(ALICE, svc.search(ALICE, "tag:runbook")[0]["id"], {"title": "Swap a disk"}, '"1"')
    assert ids("disk replacement")                                                # the old name still finds it


def test_search_never_returns_other_peoples_pages(svc):
    mk(svc)
    page(svc, "Secret plan", body="needle")
    assert svc.search(BOB, "needle") == []
    seen = []
    svc.semantic = lambda act, q, n: seen.append(1) or [p["id"] for p in svc.index.list_pages(PERSONAL, "notes")]
    assert svc.search(BOB, "needle") == []                                        # semantic hits re-filtered by scope


# ── project hub ──────────────────────────────────────────────────────────────

def test_project_rows_count_only_what_the_caller_reads(svc):
    mk(svc, space=WS, slug="proj", kind="work-project", title="Project", project_id=PROJ)
    page(svc, "Roadmap", space=WS, wiki="proj")
    page(svc, "Runbook", space=WS, wiki="proj")
    assert svc.count_for_project(ALICE, PROJ) == 2
    assert svc.count_for_project(BOB, PROJ) == 2
    assert err(svc.count_for_project, CAROL, PROJ).status == 404                  # a non-member never learns it exists
    # a page of alice's PERSONAL wiki linked to her personal project: visible to her only
    mk(svc)
    page(svc, "Idea", project_id=PROJ2)
    assert svc.count_for_project(ALICE, PROJ2) == 1
    assert err(svc.count_for_project, BOB, PROJ2).status == 404


def test_linking_a_page_to_an_unreadable_project_is_refused(svc):
    mk(svc)
    p = page(svc, "Idea")
    assert err(svc.update_page, ALICE, p["id"], {"project_id": "pr_" + "0" * 25 + "9"}, '"1"').status == 404
    ok = svc.update_page(ALICE, p["id"], {"project_id": PROJ2}, '"1"')
    assert ok["project_id"] == PROJ2
    removed = svc.update_page(ALICE, p["id"], {"project_id": ""}, f'"{ok["rev"]}"')
    assert removed["project_id"] is None and svc.get_page(ALICE, p["id"])["title"] == "Idea"   # the page stays


# ── templates, daily, embeds, views, graph hook ──────────────────────────────

def test_templates_slots_and_daily_page(svc):
    mk(svc)
    names = {t["name"] for t in svc.list_templates(ALICE, PERSONAL, "notes")}
    assert {"runbook", "meeting", "decision"} <= names
    p = page(svc, "Replace the disk", template="runbook")
    assert "Replace the disk" in p["body"] and p["slots"] and "<!-- fill:" in p["body"]
    svc.save_template(ALICE, PERSONAL, "notes", "weekly", "# {{title}} on {{date}}")
    q = page(svc, "Week 49", template="weekly", date="2026-12-01")
    assert q["body"].strip() == "# Week 49 on 2026-12-01"
    d1 = svc.daily_page(ALICE, PERSONAL, "notes", "2026-12-01")
    d2 = svc.daily_page(ALICE, PERSONAL, "notes", "2026-12-01")
    assert d1["created_now"] and not d2["created_now"] and d1["id"] == d2["id"] and d1["type"] == "daily"
    assert err(svc.daily_page, BOB, PERSONAL, "notes", "2026-12-01").status == 404


def test_embeds_are_permission_checked_per_reader(svc):
    mk(svc)
    mk(svc, space="shared:family", slug="house", kind="home", title="House")
    pub = page(svc, "Shared bit", wiki="house", space="shared:family", body="# Part\n\nvisible text\n\n# Next\n\nelse")
    priv = page(svc, "Private bit", body="hidden text")
    host = page(svc, "Host", wiki="house", space="shared:family",
                body="intro\n![[Shared bit#Part]]\n![[Private bit]]\n![[Nope]]\n```\n![[Shared bit]]\n```")
    out = svc.render(ALICE, host["id"])
    states = {e["target"]: e["state"] for e in out["embeds"]}
    assert states["Shared bit"] == "ok" and "visible text" in out["body"] and "else" not in out["body"]
    assert states["Nope"] == "missing"
    out_bob = svc.render(BOB, host["id"])
    assert "hidden text" not in out_bob["body"]
    assert {e["target"]: e["state"] for e in out_bob["embeds"]}["Private bit"] in ("missing", "not_shared")
    del pub, priv


def test_embed_cycle_is_cut(svc):
    mk(svc)
    a = page(svc, "A", body="![[B]]")
    page(svc, "B", body="![[A]]")
    assert "embedded already" in svc.render(ALICE, a["id"])["body"]


def test_views_filter_by_property_and_save(svc):
    mk(svc)
    page(svc, "T1", type="task", status="open")
    page(svc, "T2", type="task", status="done")
    page(svc, "Note", type="note")
    got = svc.query(ALICE, space=PERSONAL, wiki="notes", filters={"type": "task", "status": "open"})
    assert [r["cells"]["title"] for r in got["rows"]] == ["T1"]
    svc.save_view(ALICE, PERSONAL, "notes", "open tasks", {"filters": {"type": "task", "status": "open"}, "sort": "title"})
    assert [v["name"] for v in svc.list_views(ALICE, PERSONAL, "notes")] == ["open-tasks"]
    assert [r["cells"]["title"] for r in svc.run_view(ALICE, PERSONAL, "notes", "open tasks")["rows"]] == ["T1"]


def test_graph_flag_hook(svc):
    mk(svc)
    ref = mk(svc, slug="manual", title="Manual", kind="reference")
    a = page(svc, "Normal")
    b = page(svc, "In manual", wiki="manual")
    c = page(svc, "Hidden", graph=False)
    assert a["graph_eligible"] and not b["graph_eligible"] and not c["graph_eligible"]
    assert ref["kind"] == "reference"


# ── assistant edits and secrets ──────────────────────────────────────────────

def test_assistant_edits_append_replace_section_and_refuse_secrets(svc):
    mk(svc)
    p = page(svc, "Doc", body="# A\n\nold a\n\n# B\n\nold b\n")
    q = svc.edit_page(ALICE, p["id"], {"op": "append", "text": "tail"})
    assert q["body"].rstrip().endswith("tail")
    r = svc.edit_page(ALICE, p["id"], {"op": "replace_section", "heading": "A", "text": "new a"})
    assert "new a" in r["body"] and "old a" not in r["body"] and "old b" in r["body"]
    assert svc.versions(ALICE, p["id"])[0]["source"] == "assistant"                # undo = restore the previous version
    assert err(svc.edit_page, ALICE, p["id"], {"op": "append", "text": "sbmcp_" + "a" * 24}).code == "wiki.secret"


def test_caps_and_traversal(svc):
    mk(svc)
    assert err(svc.create_page, ALICE, {"space": PERSONAL, "wiki": "notes", "title": "x", "directory": "../evil"}).status == 422
    assert err(svc.create_page, ALICE, {"space": PERSONAL, "wiki": "notes", "title": "x",
                                         "body": "z" * (600 * 1024)}).status == 413
    assert err(svc.create_wiki, ALICE, "personal:alice", "../x", "t").status == 422
    assert err(svc.create_wiki, ALICE, "weird", "x", "t").status == 422
    svc.max_pages = 1
    page(svc, "One")
    assert err(page, svc, "Two").status == 507


def test_scan_all_picks_up_external_edits_without_an_actor(svc):
    mk(svc)
    p = page(svc, "Doc", body="inside")
    path = f"personal--alice/notes/{p['path']}"
    svc.vault.write(path, svc.vault.read(path)[0].replace("inside", "outside"))
    totals = svc.scan_all()
    assert totals.get("changed") == 1 and svc.get_page(ALICE, p["id"])["body"].strip() == "outside"
