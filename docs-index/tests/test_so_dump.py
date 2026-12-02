# SPDX-License-Identifier: AGPL-3.0-only
"""Stack Overflow from the official dump: filters, attribution, dedup, streaming, resume (SPEC 781). Mini synthetic dump."""
import gzip
import html
import json
from pathlib import Path

import pytest

from docs_index import build as B
from docs_index import guards
from docs_index.search import DocsIndex
from docs_index.shard import Shard
from docs_index.so_dump import SoDump, parse_tags, row, tag_lang, versions_of


def post(**kw):
    # a real dump has one row per line: newlines and tabs inside an attribute are character references
    a = " ".join(f'{k}="{html.escape(str(v), quote=True).replace(chr(10), "&#xA;").replace(chr(9), "&#x9;")}"' for k, v in kw.items())
    return f"  <row {a} />\n"


def dump(tmp: Path, gz=False) -> tuple[str, str]:
    q = lambda i, tags, title, body, date="2020-03-01T10:00:00.000", score=10, acc=None, closed=None, owner=7: post(
        Id=i, PostTypeId=1, **({"AcceptedAnswerId": acc} if acc else {}), CreationDate=date, Score=score, Body=body, OwnerUserId=owner, Title=title,
        Tags="|" + "|".join(tags) + "|", **({"ClosedDate": closed} if closed else {}))
    a = lambda i, parent, body, score, date="2020-03-02T10:00:00.000", owner=8, name=None: post(
        Id=i, PostTypeId=2, ParentId=parent, CreationDate=date, Score=score, Body=body, OwnerUserId=owner, **({"OwnerDisplayName": name} if name else {}))
    code = "<pre><code>if (a &lt; b &amp;&amp; c) {\n\tprintf(\"%d\", x);   \n}\n</code></pre>"
    rows = [
        q(1, ["kotlin", "kotlin-coroutines"], "How to cancel a coroutine?", "<p>I use <code>launch</code>.</p>", acc=3),
        a(2, 1, "<p>second try</p>", 4),
        a(3, 1, "<p>Call <code>job.cancel()</code> and check isActive.</p>" + code, 87),
        q(4, ["python"], "Weak question", "<p>x</p>"),
        a(5, 4, "<p>meh</p>", 2),
        q(6, ["python", "python-3.x"], "Sort a dict by value", "<p>how</p>", date="2012-05-01T10:00:00.000"),
        a(7, 6, "<p>Use <code>sorted(d.items(), key=lambda kv: kv[1])</code></p>", 31, date="2012-05-02T10:00:00.000", owner=0, name="Old Timer"),
        a(8, 6, "<p>Another way with operator.itemgetter</p>", 22, date="2012-05-03T10:00:00.000"),
        q(9, ["oracle-database"], "Out of perimeter", "<p>x</p>", acc=10),
        a(10, 9, "<p>yes</p>", 50),
        q(11, ["git"], "Closed question", "<p>x</p>", acc=12, closed="2021-01-01T00:00:00.000"),
        a(12, 11, "<p>closed</p>", 40),
        q(13, ["python"], "sort a dict by VALUE", "<p>same</p>", score=3),             # duplicate title, weaker answer
        a(14, 13, "<p>fewer votes answer</p>", 6),
        q(15, ["docker", "docker-compose"], "Wait for the db", "<p>healthy?</p>", acc=16, date="2022-01-01T00:00:00.000"),
        a(16, 15, "<p>Use <code>condition: service_healthy</code></p>", 12, date="2022-01-02T00:00:00.000", owner=9),
    ]
    body = '<?xml version="1.0" encoding="utf-8"?>\n<posts>\n' + "".join(rows) + "</posts>\n"
    users = '<?xml version="1.0" encoding="utf-8"?>\n<users>\n' + "".join(post(Id=i, DisplayName=n) for i, n in ((8, "Ann"), (9, "Bo & Co"), (7, "Q Asker"))) + "</users>\n"
    p, u = tmp / ("Posts.xml.gz" if gz else "Posts.xml"), tmp / "Users.xml"
    (p.write_bytes(gzip.compress(body.encode())) if gz else p.write_text(body))
    u.write_text(users)
    return str(p), str(u)


def units(tmp, **kw):
    p, u = dump(tmp)
    d = SoDump(p, u, str(tmp / "stage"), **kw)
    d.prepare()
    return {x["id"]: x for _, us in d.units() for x in us}, d


def test_helpers():
    assert parse_tags("&lt;python&gt;&lt;pandas&gt;") == ["python", "pandas"] and parse_tags("<a><b-c>") == ["a", "b-c"] and parse_tags("|a|b-c|") == ["a", "b-c"]
    assert tag_lang("kotlin-coroutines") == "kotlin" and tag_lang("go") == "go" and tag_lang("golang") == "go" and tag_lang("oracle-database") is None
    assert tag_lang("android-studio") == "android" and tag_lang("python", {"kotlin"}) is None
    assert versions_of(["python-3.x", "java-8", "kotlin-1.9", "pandas"]) == ["python 3.x", "java 8", "kotlin 1.9"]
    assert row("not a row") is None and row('  <row Id="1" Title="a &amp; b" />')["Title"] == "a &amp; b"


def test_filters_selection_and_best_answer(tmp_path):
    us, _ = units(tmp_path)
    assert set(us) == {"so:1", "so:6", "so:15"}            # weak, out of perimeter, closed, duplicate: all out
    assert us["so:1"]["answer_id"] == "3" and us["so:1"]["accepted"] == 1 and us["so:1"]["score"] == 87
    assert us["so:6"]["answer_id"] == "7" and "A2 (+22)" in us["so:6"]["text"]       # second answer >= 20 kept in the unit


def test_attribution_licence_date_link_and_versions(tmp_path):
    us, _ = units(tmp_path)
    a = us["so:1"]
    assert (a["author"], a["licence"], a["year"], a["url_path"]) == ("Ann", "CC BY-SA 4.0", 2020, "questions/1")
    assert "date:2020-03-02" not in a["tags"] and "date:2020-03-01" in a["tags"]
    old = us["so:6"]
    assert old["author"] == "Old Timer" and old["licence"] == "CC BY-SA 3.0"          # a 2012 post: the stricter licence, copy: no
    assert "version:python-3.x" in old["tags"] or "version:python-3" in old["tags"]
    assert us["so:15"]["author"] == "Bo & Co" and us["so:15"]["hot"] == 1 and us["so:1"]["hot"] == 1 and us["so:6"]["hot"] == 0


def test_code_is_kept_byte_for_byte(tmp_path):
    us, _ = units(tmp_path)
    assert 'if (a < b && c) {\n\tprintf("%d", x);   \n}' in us["so:1"]["text"]


def test_dedup_keeps_the_best_scored_duplicate(tmp_path):
    us, _ = units(tmp_path)
    assert "so:13" not in us and "so:6" in us


def test_hot_only_emits_the_hot_subset_of_a_full_staging(tmp_path):
    p, u = dump(tmp_path)
    d = SoDump(p, u, str(tmp_path / "stage"))
    d.prepare()
    full = {x["id"] for _, us in d.units() for x in us}
    hot = {x["id"] for _, us in d.units(hot_only=True) for x in us}
    assert hot and hot < full and all(x["hot"] for _, us in d.units(hot_only=True) for x in us)


def test_hot_tier_and_langs_subset(tmp_path):
    us, _ = units(tmp_path, tier="hot")
    assert set(us) == {"so:1", "so:15"}                          # accepted and score >= 10 (so:6 is not accepted)
    t2 = tmp_path / "b"; t2.mkdir()
    us2, _ = units(t2, langs={"docker"})
    assert set(us2) == {"so:15"}


def test_gzip_dump_and_missing_7zip(tmp_path, monkeypatch):
    p, u = dump(tmp_path, gz=True)
    d = SoDump(p, u, str(tmp_path / "s"))
    d.prepare()
    assert sum(len(x) for _, x in d.units()) == 3
    import docs_index.so_dump as sd
    monkeypatch.setattr(sd.shutil, "which", lambda _: None)
    with pytest.raises(RuntimeError, match="7-zip"):
        sd.open_dump(str(tmp_path / "x.7z"))


def test_phases_are_skipped_on_restart_and_cursor_resumes(tmp_path):
    p, u = dump(tmp_path)
    d = SoDump(p, u, str(tmp_path / "s"))
    d.prepare()
    assert d.done("pass1") and d.done("pass2") and d.done("pass3")
    Path(p).write_text("garbage")                                  # a finished phase is not read again
    d2 = SoDump(p, u, str(tmp_path / "s"))
    d2.prepare()
    allq = [q for _, us in d2.units() for q in [x["id"] for x in us]]
    after = [x["id"] for _, us in d2.units(start=1) for x in us]
    assert allq == ["so:1", "so:6", "so:15"] and after == ["so:6", "so:15"]


def test_build_from_dump_with_resume_and_local_staging(tmp_path, fake):
    p, u = dump(tmp_path)
    plan = B.default_plan("", "", so_dump={"posts": p, "users": u, "staging": str(tmp_path / "st"), "tier": "full", "langs": []})
    assert plan["shards"]["so"][0]["type"] == "sodump"
    class E:
        name = fake.name
        embed = staticmethod(fake.embed)
    out = tmp_path / "idx"
    assert B.build_shard("so", plan["shards"]["so"], str(out), embedder=E, log=lambda *_: None) == 0
    sh = Shard(out, "so")
    assert sh.manifest["units"] == 3 and sh.get_by_id("so:6")["licence"] == "CC BY-SA 3.0"
    r = DocsIndex(out, embed=fake.embed_one, embed_name=fake.name).search("cancel a coroutine job", source="stackoverflow")
    assert r["results"][0]["id"] == "so:1" and r["results"][0]["copy"] == "ask"
    assert "Ann" in r["results"][0]["attribution"] and "CC BY-SA 4.0" in r["results"][0]["attribution"]


# -------------------------------------------------------------------------------------------- guards
class Clock:
    t = 0.0
    def __call__(self): return self.t


def test_guard_stops_on_load_gpu_memory_and_budget():
    c = Clock()
    load = [10.0]; gpu = [8000]
    g = guards.Guard(load=lambda: load[0], gpu=lambda: gpu[0], clock=c, every=15)
    assert g.reason() is None
    c.t += 20; load[0] = 41.0
    assert "load 41" in g.reason()
    c.t += 20; load[0] = 5; gpu[0] = 1500
    assert "1500 MiB free" in g.reason()
    c.t += 20; gpu[0] = -1
    assert "did not answer" in g.reason()
    c.t += 20; gpu[0] = None                                     # no nvidia-smi: not a reason to stop
    assert g.reason() is None
    spent = [0.0]
    b = guards.Guard(max_gpu_seconds=600, gpu_seconds=lambda: spent[0], load=lambda: 0, gpu=lambda: 9999, clock=c)
    assert b.reason() is None
    spent[0] = 601
    assert "GPU time budget" in b.reason()


def test_guard_asks_the_gpu_at_most_every_15_seconds():
    c = Clock(); calls = []
    g = guards.Guard(load=lambda: 0, gpu=lambda: calls.append(1) or 9000, clock=c, every=15)
    for _ in range(50):
        g.reason(); c.t += 0.1
    assert len(calls) == 1


def test_loadavg_and_gpu_free_parsing(tmp_path):
    f = tmp_path / "loadavg"; f.write_text("12.50 9.00 8.00 3/900 123\n")
    assert guards.loadavg1(str(f)) == 12.5 and guards.loadavg1(str(tmp_path / "none")) == 0.0
    class R:
        returncode = 0; stdout = "3071\n"
    assert guards.gpu_free_mib(run=lambda *a, **k: R()) == 3071
    def boom(*a, **k): raise FileNotFoundError
    assert guards.gpu_free_mib(run=boom) is None
    import subprocess
    def slow(*a, **k): raise subprocess.TimeoutExpired("x", 1)
    assert guards.gpu_free_mib(run=slow) == -1


def test_build_does_not_start_when_unsafe_and_resumes_later(tmp_path, fake):
    tree = tmp_path / "t"; tree.mkdir(); (tree / "a.md").write_text("# A\n\nhello world doc text here for testing.")
    inputs = [{"type": "tree", "dir": str(tree), "shard": "ours", "book": "b", "licence": "MIT", "url": "https://x"}]
    class E:
        name = fake.name
        embed = staticmethod(fake.embed)
        seconds = 0.0
    busy = guards.Guard(load=lambda: 99.0, check_gpu=False)
    assert B.build_shard("ours", inputs, str(tmp_path / "o"), embedder=E, log=lambda *_: None, guard=busy) == B.EX_RESUME
    assert not (tmp_path / "o" / "ours.manifest.json").exists()
    assert B.build_shard("ours", inputs, str(tmp_path / "o"), embedder=E, log=lambda *_: None, guard=guards.Guard(load=lambda: 1.0, check_gpu=False)) == 0


def test_single_stream_lock_and_fuse_refusal(tmp_path):
    keep = guards.single_stream(tmp_path)
    with pytest.raises(guards.AlreadyRunning):
        guards.single_stream(tmp_path)
    keep.close()
    guards.single_stream(tmp_path).close()
    mounts = tmp_path / "mounts"
    mounts.write_text("shfs /mnt/user fuse.shfs rw 0 0\n/dev/nvme0n1p1 /mnt/cache btrfs rw 0 0\n")
    with pytest.raises(RuntimeError, match="FUSE"):
        guards.refuse_fuse("/mnt/user/projects/x", mounts=str(mounts))
    guards.refuse_fuse("/mnt/cache/appdata/x", mounts=str(mounts))
