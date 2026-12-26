# SPDX-License-Identifier: MPL-2.0
"""The weekly audit (SPEC §999.8): every finding on a fixture tree, ONE batch a week, read-only, and no archive rotation unless the owner's policy asks.
Invented names only."""

# ruff: noqa: F811

from assist.filing import audit as A, proposer as PR
from assist.filing.log import DAY
from test_filing_cards import BILLS, INB, NOW, WORKS, policy, run, world  # noqa: F401  (world and web are fixtures shared from the cards tests)


ARCH = "1b000000-0000-0000-0000-0000000000a1"
OLD = NOW - 800 * DAY


def seed(ff):
    """Houses: Bills (policy), Works (policy), To sort (inbox), plus a messy tree."""
    def f(parent, name, data, mtime=OLD, **doc):
        u = ff.add("houses", parent, name, data)
        ff.items["houses"][u]["mtime"] = mtime
        if doc:
            ff.items["houses"][u]["doc"] = doc
        return u
    out = {}
    out["code"] = f(BILLS, "001 Gas bill January (2).pdf", b"a")
    out["caps"] = f(BILLS, "ELECTRICITY BILL.pdf", b"b")
    out["dup1"] = f(BILLS, "Water bill.pdf", b"same-bytes")
    out["dup2"] = f(WORKS, "Water bill copy.pdf", b"same-bytes")
    out["mis"] = f(WORKS, "Electricity invoice.pdf", b"m", doc_type="invoice", correspondent="Energy Example", text="gas electricity")
    out["fine"] = f(BILLS, "2026-01-03 Internet.pdf", b"i", doc_type="invoice", correspondent="Energy Example")
    ff.mkdir("houses", "1b000000-0000-0000-0000-0000000000b1", "Random stuff", "root-h")
    ff.mkdir("houses", "1b000000-0000-0000-0000-0000000000b2", "Empty old", "root-h")
    ff.items["houses"]["1b000000-0000-0000-0000-0000000000b1"]["mtime"] = NOW
    ff.items["houses"]["1b000000-0000-0000-0000-0000000000b2"]["mtime"] = OLD
    ff.items["houses"]["1b000000-0000-0000-0000-0000000000b1"]["mtime"] = OLD
    out["stale"] = f(INB, "Old scan.pdf", b"s")
    return out


def audit(ff, st, week="2026-W52", **kw):
    ctx = run(PR.load_context(ff, "alice", st.log, now=NOW))
    return run(A.run(ff, ctx, st, week, NOW)), ctx


def test_every_finding_on_a_messy_tree_and_nothing_is_touched(world):
    ff, st = world
    ids = seed(ff)
    before = {u: (i["parent"], i["name"]) for u, i in ff.items["houses"].items()}
    res, _ctx = audit(ff, st)
    assert before == {u: (i["parent"], i["name"]) for u, i in ff.items["houses"].items()}, "the audit is read-only"
    assert not [c for c in ff.calls if c[0] in ("ops", "put")]
    items = {(a["kind"], a["item_uid"]): a for a in st.audit_open("alice")}
    assert ("rename", ids["code"]) in items and items[("rename", ids["code"])]["payload"]["to"] == "Gas bill January.pdf"
    assert items[("rename", ids["caps"])]["payload"]["to"] == "Electricity bill.pdf"
    assert ("move", ids["mis"]) in items and items[("move", ids["mis"])]["payload"]["to"] == ["Bills"], "layer 1 points to Bills, Works scores nothing for it"
    assert ("move", ids["fine"]) not in items and ("rename", ids["fine"]) not in items
    kinds = {a["kind"] for a in items.values()}
    assert {"duplicate", "unknown_folder", "empty_folder"} <= kinds
    assert not any(a["kind"] == "move" and a["item_uid"] == ids["dup1"] for a in items.values())
    assert res["stale_inbox"] == 1 and res["complete"] and res["stored"] == len(items)
    assert all(a["fp"] for a in items.values())


def test_one_batch_a_week_and_the_sealed_names(world):
    ff, st = world
    seed(ff)
    assert audit(ff, st)[0]["stored"] > 0
    assert audit(ff, st)[0]["stored"] == 0, "the week already has its batch"
    assert audit(ff, st, week="2026-W53")[0]["stored"] > 0, "next week, a new one"
    import pathlib
    blob = b"".join(p.read_bytes() for p in pathlib.Path(st.dir).glob("filing_cards.sqlite*"))
    assert b"Gas bill January" not in blob and b"Random stuff" not in blob


def test_a_file_a_person_placed_is_left_alone(world):
    ff, st = world
    ids = seed(ff)
    st.log.plan("alice", kind="move", source="inbox", space_from="houses", parent_from_uid=INB, name_from="x", space_to="houses", parent_to_uid=WORKS, name_to="x",
                item_uid=ids["mis"], content_hash="", op_ids=["o"], mode="ask", decided_by="person", confidence=1.0, evidence=[], now=NOW - 5 * DAY)
    rid = st.log._c().execute("SELECT id FROM move_log").fetchone()[0]
    st.log.settle(rid, "done")
    audit(ff, st)
    assert not [a for a in st.audit_open("alice") if a["kind"] == "move" and a["item_uid"] == ids["mis"]]


def test_the_batch_is_capped_and_a_bounded_walk_says_it_is_incomplete(world, monkeypatch):
    ff, st = world
    for i in range(30):
        u = ff.add("houses", BILLS, f"{100 + i} Bill {i}.pdf", b"x%d" % i)
        ff.items["houses"][u]["mtime"] = OLD
    res, _ = audit(ff, st)
    assert res["found"]["renames"] == 30 and res["stored"] <= sum(A.BATCH.values())
    assert len([a for a in st.audit_open("alice") if a["kind"] == "rename"]) == A.BATCH["rename"]
    monkeypatch.setattr(A, "CALLS", 1)
    res2, _ = audit(ff, st, week="2026-W53")
    assert res2["complete"] is False
    assert not [a for a in st.audit_open("alice") if a["kind"] in ("empty_folder", "drift")], "a partial walk never says «gone» or «empty»"


def test_no_archive_rotation_unless_the_policy_has_a_rule_and_the_target_exists(world):
    ff, st = world
    ids = seed(ff)
    ff.mkdir("houses", ARCH, "Archive", "root-h")
    ff.mkdir("houses", "1b000000-0000-0000-0000-0000000000c1", "Bills", ARCH)
    ff.pols["houses"] = policy("houses", roles={"inbox": {"name": "To sort", "uid": INB}, "archive": {"name": "Archive", "uid": ARCH}})
    audit(ff, st)
    assert not [a for a in st.audit_open("alice") if a["payload"].get("rotation")], "nobody asked for rotation: none"
    ff.pols["houses"] = policy("houses", roles={"inbox": {"name": "To sort", "uid": INB}, "archive": {"name": "Archive", "uid": ARCH}},
                               archive_rotation=[{"from": "Bills", "older_than_months": 24, "to": "archive", "keep_last": 1}])
    audit(ff, st, week="2026-W53")
    rot = [a for a in st.audit_open("alice") if a["payload"].get("rotation")]
    assert rot and all(a["kind"] == "move" and a["payload"]["to"] == ["Archive", "Bills"] and len(a["payload"]["to"]) <= 3 for a in rot)
    # the destination does not exist: reported, never created
    ff.items["houses"].pop("1b000000-0000-0000-0000-0000000000c1")
    audit(ff, st, week="2026-W54")
    assert [a for a in st.audit_open("alice") if a["kind"] == "rotation_target_missing"]
    assert not [c for c in ff.calls if c[0] == "ops"]


def test_clean_name_follows_the_policy_and_keeps_the_extension():
    f = ["numeric_codes", "all_caps", "trailing_copy_suffix"]
    assert A.clean_name("001 Gas bill (2).pdf", f) == "Gas bill.pdf"
    assert A.clean_name("REPORT.PDF", f) == "Report.PDF"
    assert A.clean_name("Report copy.pdf", f) == "Report.pdf" and A.clean_name("Normal name.pdf", f) == "Normal name.pdf"
    assert A.clean_name("Report (2).pdf", []) == "Report (2).pdf", "only what the policy forbids"
    assert A.clean_name("123.pdf", f) == "123.pdf", "never an empty name"


def test_pictures_are_not_the_audits_business(world):
    ff, st = world
    for name in ("IMG_0001.JPG", "001 Holiday.jpg", "CLIP.MP4"):
        u = ff.add("houses", BILLS, name, name.encode())
        ff.items["houses"][u].update(mtime=OLD, mime="image/jpeg" if name.endswith("jpg") or name.endswith("JPG") else "video/mp4",
                                     doc={"doc_type": "photo", "correspondent": "Energy Example", "text": "gas electricity"})
    res, _ = audit(ff, st)
    assert res["found"]["renames"] == 0 and res["found"]["moves"] == 0, "no rename of IMG_0001.JPG, no move of a holiday photo"


def test_a_filing_a_person_moved_back_counts_against_the_space(world, monkeypatch):
    from assist.filing import gate as G
    ff, st = world
    rows = []
    for i in range(12):
        u = ff.add("houses", BILLS, f"Bill {i}.pdf", b"b%d" % i)
        rid = st.log.plan("alice", kind="move", source="inbox", space_from="houses", parent_from_uid=INB, name_from=f"Bill {i}.pdf", space_to="houses", parent_to_uid=BILLS,
                          name_to=f"Bill {i}.pdf", item_uid=u, content_hash="", op_ids=[f"o{i}"], mode="auto", decided_by="rule:r1", confidence=0.95, evidence=["rule:r1"], now=NOW - DAY)
        st.log.settle(rid, "done")
        rows.append((u, rid))
    assert G.tripped(st.log, "alice", "houses", NOW) is None
    for u, _ in rows[:3]:
        ff.items["houses"][u]["parent"] = WORKS                      # the person took them out of Bills themselves
    ctx = run(PR.load_context(ff, "alice", st.log, now=NOW))
    assert run(A.detect_human_moves(ff, st, "alice", NOW)) == 3
    assert run(A.detect_human_moves(ff, st, "alice", NOW)) == 0, "marked once"
    assert G.tripped(st.log, "alice", "houses", NOW) == {"filings": 12, "bad": 3}, "3 of 12 = 25%"
    assert ctx.person == "alice"
