# SPDX-License-Identifier: AGPL-3.0-only
"""The Xcode documentation shard: DocC render JSON -> a local-only shard (SPEC 781.6). Synthetic API, no Apple text."""
import json
from pathlib import Path

import pytest

from docs_index import build as B
from docs_index.licence import copy_flag
from docs_index.search import DocsIndex
from docs_index.shard import Shard
from docs_index.xcode import LICENCE, find_roots, iter_docc, render_node_text

REFS = {"doc://x/documentation/FrobKit/FrobStyle": {"title": "FrobStyle"}, "doc://x/documentation/FrobKit/FrobView/spin()": {"title": "spin()"}}


def node(title, abstract, decl, extra=None, topics=None):
    n = {"identifier": {"url": f"doc://x/documentation/FrobKit/{title}", "interfaceLanguage": "swift"},
         "metadata": {"title": title, "modules": [{"name": "FrobKit"}], "roleHeading": "Structure"},
         "abstract": [{"type": "text", "text": abstract}],
         "primaryContentSections": [{"kind": "declarations", "declarations": [{"tokens": [{"kind": "keyword", "text": "struct "}, {"kind": "identifier", "text": decl}]}]}] + (extra or []),
         "references": REFS}
    if topics:
        n["topicSections"] = topics
    return n


def archive(root: Path):
    d = root / "Frob.doccarchive" / "data" / "documentation" / "frobkit"
    d.mkdir(parents=True)
    content = {"kind": "content", "content": [
        {"type": "heading", "level": 2, "text": "Spinning"},
        {"type": "paragraph", "inlineContent": [{"type": "text", "text": "Call "}, {"type": "reference", "identifier": "doc://x/documentation/FrobKit/FrobView/spin()"},
                                                {"type": "text", "text": " to rotate the view; see "}, {"type": "codeVoice", "code": "FrobStyle"}, {"type": "text", "text": "."}]},
        {"type": "codeListing", "syntax": "swift", "code": ["FrobView()", "    .spin()"]},
        {"type": "unorderedList", "items": [{"content": [{"type": "paragraph", "inlineContent": [{"type": "text", "text": "Works inside any container."}]}]}]},
        {"type": "aside", "style": "note", "name": "Note", "content": [{"type": "paragraph", "inlineContent": [{"type": "text", "text": "Animations respect reduced motion."}]}]},
    ]}
    (d / "frobview.json").write_text(json.dumps(node("FrobView", "A made-up view that spins its content for tests.", "FrobView", [content],
                                                     [{"title": "Styling", "identifiers": ["doc://x/documentation/FrobKit/FrobStyle"]}])))
    (d / "frobstyle.json").write_text(json.dumps(node("FrobStyle", "A made-up style that decides how fast a FrobView spins.", "FrobStyle")))
    (d / "tiny.json").write_text(json.dumps({"abstract": [{"type": "text", "text": "x"}], "metadata": {"title": "t"}}))    # too short: skipped
    (d / "broken.json").write_text("{not json")
    return root / "Frob.doccarchive"


def test_find_roots_accepts_an_archive_or_a_folder_of_them(tmp_path):
    a = archive(tmp_path)
    assert find_roots(a) == [a / "data" / "documentation"]
    assert find_roots(tmp_path) == [a / "data" / "documentation"]
    assert find_roots(tmp_path / "nope") == []


def test_render_node_text_keeps_declarations_code_lists_and_resolves_references(tmp_path):
    a = archive(tmp_path)
    title, text = render_node_text(json.loads((a / "data/documentation/frobkit/frobview.json").read_text()))
    assert title == "FrobView"
    assert "```swift\nstruct FrobView\n```" in text and "```swift\nFrobView()\n    .spin()\n```" in text
    assert "Call spin() to rotate the view; see `FrobStyle`." in text
    assert "- Works inside any container." in text and "Note: Animations respect reduced motion." in text
    assert "## Styling\nFrobStyle" in text


def test_units_are_proprietary_and_copy_no(tmp_path):
    units = [u for _, us in iter_docc(archive(tmp_path)) for u in us]
    assert units and {u["licence"] for u in units} == {LICENCE}
    assert all(copy_flag(u["licence"]) == "no" for u in units)
    assert all(u["id"].startswith("swiftui-xcode:frobkit/") for u in units)
    assert units[0]["url_path"].startswith("https://developer.apple.com/documentation/")


def test_build_makes_a_local_only_shard_that_search_finds(tmp_path, fake):
    a = archive(tmp_path)
    plan = B.default_plan(str(tmp_path / "nozim"), str(tmp_path / "nosrc"), str(a))
    assert plan["shards"]["swiftui-xcode"][0]["local_only"] is True
    class E:
        name = fake.name
        embed = staticmethod(fake.embed)
    out = tmp_path / "idx"
    assert B.build_shard("swiftui-xcode", plan["shards"]["swiftui-xcode"], str(out), embedder=E, log=lambda *_: None) == 0
    m = json.loads((out / "swiftui-xcode.manifest.json").read_text())
    assert m["local_only"] is True and m["units"] >= 2 and set(m["licences"]["frobkit"]) == {LICENCE}
    r = DocsIndex(out, embed=fake.embed_one, embed_name=fake.name).search("spin a FrobView", source="xcode")
    assert r["results"] and r["results"][0]["copy"] == "no" and r["results"][0]["source_label"] == "Xcode documentation"
    assert Shard(out, "swiftui-xcode").manifest["local_only"] is True


def test_resume_and_changed_page_reembed_only_that_page(tmp_path, fake):
    a = archive(tmp_path)
    inputs = B.default_plan("", "", str(a))["shards"]["swiftui-xcode"]
    class E:
        name = fake.name
        embed = staticmethod(fake.embed)
    out = tmp_path / "idx"
    assert B.build_shard("swiftui-xcode", inputs, str(out), embedder=E, log=lambda *_: None) == 0
    n0 = fake.units
    p = a / "data/documentation/frobkit/frobstyle.json"
    d = json.loads(p.read_text()); d["abstract"] = [{"type": "text", "text": "A made-up style, now described with different words entirely."}]
    p.write_text(json.dumps(d))
    assert B.build_shard("swiftui-xcode", inputs, str(out), embedder=E, log=lambda *_: None) == 0
    assert 0 < fake.units - n0 <= 2


def test_the_server_side_never_offers_it(tmp_path, fake):
    pytest.importorskip("fastapi")
    try:
        from docs_index.profiles import pack_listing, servable
    except ImportError:
        pytest.skip("profiles.py arrives with the pack PR")
    a = archive(tmp_path)
    class E:
        name = fake.name
        embed = staticmethod(fake.embed)
    B.build_shard("swiftui-xcode", B.default_plan("", "", str(a))["shards"]["swiftui-xcode"], str(tmp_path / "idx"), embedder=E, log=lambda *_: None)
    assert servable(tmp_path / "idx", "swiftui-xcode.sqlite") is None
    assert all(s["name"] != "swiftui-xcode" for p in ("lite", "full") for s in pack_listing(tmp_path / "idx", p)["shards"])
