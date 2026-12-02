# SPDX-License-Identifier: AGPL-3.0-only
"""The other corpora: HTML trees, RFC text, the source catalogue and the (never-run) acquisition script."""
import json
import re
import subprocess
from pathlib import Path

from docs_index import build as B
from docs_index.licence import copy_flag
from docs_index.search import DocsIndex
from docs_index.sources import iter_html_dir, iter_rfc, rfc_to_markdown

ROOT = Path(__file__).resolve().parent.parent
RFC = """Network Working Group                                           J. Doe
Request for Comments: 9999                                    Example Org
                                                              March 2030

                       The Frobnicate Transfer Protocol

1.  Introduction

   This document defines the Frobnicate Transfer Protocol (FTP-F), a
   made-up protocol used only to test the loader.

RFC 9999                  Frobnicate Transfer              March 2030


Doe                       Standards Track                      [Page 1]

\fRFC 9999                  Frobnicate Transfer              March 2030

2.  Operation

2.1.  Handshake

   The client sends HELLO and the server answers WELCOME.

         +-------+   HELLO   +--------+
         |client |---------->| server |
         +-------+           +--------+
"""


def test_rfc_loader_drops_page_furniture_and_splits_sections(tmp_path):
    (tmp_path / "rfc9999.txt").write_text(RFC)
    (tmp_path / "rfc-index.txt").write_text("not an rfc")
    title, md = rfc_to_markdown(RFC)
    assert title == "The Frobnicate Transfer Protocol" and "[Page 1]" not in md and "RFC 9999 " not in md
    assert "## 1. Introduction" in md and "### 2.1. Handshake" in md
    units = [u for _, us in iter_rfc(str(tmp_path)) for u in us]
    assert units and all(u["id"].startswith("rfc:rfc9999#") and u["licence"].startswith("IETF Trust") for u in units)
    assert any("HELLO and the server answers WELCOME" in u["text"] for u in units)
    assert any("|client |---------->| server |" in u["text"] for u in units)                    # the diagram is kept
    assert copy_flag(units[0]["licence"]) == "ask" and units[0]["url_path"] == "https://www.rfc-editor.org/rfc/rfc9999"


def test_html_tree_loader(tmp_path):
    (tmp_path / "tutorial").mkdir()
    (tmp_path / "tutorial" / "venv.html").write_text("<html><head><title>Virtual Environments</title></head><body><div class='body'><h1>Virtual Environments</h1>"
                                                    "<p>Create one with <code>python -m venv .venv</code> and activate it before installing packages with pip.</p></div></body></html>")
    (tmp_path / "genindex.html").write_text("<html><body><div class='body'>index index index index index index index index index index index index</div></body></html>")
    units = [u for _, us in iter_html_dir(str(tmp_path), shard="official", book="python-docs", licence="PSF-2.0", url_base="https://docs.python.org/3") for u in us]
    assert len(units) == 1 and "`python -m venv .venv`" in units[0]["text"] and units[0]["url_path"].startswith("https://docs.python.org/3/tutorial/venv.html")
    assert copy_flag("PSF-2.0") == "ok"


def test_plan_discovers_official_and_rfc_trees(tmp_path):
    for d in ("rust-book", "python-docs", "rfc", "go-docs"):
        (tmp_path / d).mkdir()
    plan = B.default_plan("", str(tmp_path))["shards"]
    assert {i["book"] for i in plan["official"]} == {"rust-book", "go", "python-docs"}
    assert plan["rfc"][0]["type"] == "rfc"


def test_catalogue_is_complete_and_consistent():
    cat = json.loads((ROOT / "sources" / "catalog.json").read_text())
    ids = [s["id"] for s in cat["sources"]]
    assert len(ids) == len(set(ids))
    for s in cat["sources"]:
        assert {"id", "shard", "what", "licence", "copy", "fetch", "update", "attribution"} <= set(s), s["id"]
        assert not re.search(r"/mnt/|/root/|192\.168|\.efcc\.", json.dumps(s)), f"{s['id']}: a host path or address"
        if s.get("verify_at_download") is True:
            assert s["copy"].startswith("no"), f"{s['id']}: an unverified licence must be copy: no"
    by = {s["id"]: s for s in cat["sources"]}
    assert by["android-docs"]["status"] == "deferred" and by["xcode-docs"]["local_only"] is True
    assert by["stackoverflow-dump"]["copy"].startswith("ask") and "3.0" in by["stackoverflow-dump"]["licence"]
    assert copy_flag("CC BY-SA 3.0") == "no" and copy_flag("CC BY-SA 4.0") == "ask" and copy_flag("MIT OR Apache-2.0") == "ok"


def test_acquire_script_is_a_dry_run_unless_told(tmp_path):
    env = {"PATH": "/usr/bin:/bin:/usr/local/bin", "DOCS_RAW_DIR": str(tmp_path / "raw"), "DOCS_SRC_DIR": str(tmp_path / "src")}
    for cid in ("stackoverflow-dump", "python-docs", "rust-book", "rfc", "stackexchange-sites"):
        r = subprocess.run(["bash", str(ROOT / "deploy" / "acquire.sh"), cid], capture_output=True, text=True, env=env, timeout=30)
        assert r.returncode == 0 and r.stdout.count("+ ") >= 1, (cid, r.stderr)
    assert not (tmp_path / "raw").exists() and not (tmp_path / "src").exists()                  # nothing was created
    lst = subprocess.run(["bash", str(ROOT / "deploy" / "acquire.sh"), "LIST"], capture_output=True, text=True, env=env, timeout=30).stdout
    assert "stackoverflow-dump" in lst and "rfc" in lst
    assert subprocess.run(["bash", str(ROOT / "deploy" / "acquire.sh"), "nope"], capture_output=True, env=env, timeout=30).returncode == 2


# ── Kotlin / Compose Multiplatform / Ktor / Tauri trees, and Linux man pages (SPEC 781.2.E and 781.2.B) ────────────
from docs_index.licence import copy_flag as _copy
from docs_index.sources import iter_tree, man_page_units, tree_files

MAN_HTML = """<html><head><title>ferror - Man Page</title></head><body><div id="content"><h1>ferror - Man Page</h1>
<h2>Examples (TL;DR)</h2><ul><li>Check a stream: <code>ferror(f)</code></li></ul><p>tldr.sh</p>
<h2>Synopsis</h2><pre>#include &lt;stdio.h&gt;
int ferror(FILE *stream);</pre>
<h2>Description</h2><p>The function ferror() tests the error indicator for the stream pointed to by stream, returning nonzero if it is set.</p>
<h2>Info</h2><p>2024-07-23 Linux man-pages 6.13</p></div></body></html>""".encode()


def test_man_page_units_url_licence_author_and_tldr_cut():
    units = man_page_units(MAN_HTML, "www.mankier.com/3/ferror")
    assert units and all(u["url_path"].startswith("https://www.mankier.com/3/ferror") for u in units)    # absolute: no doubled host
    assert all(u["title"].startswith("ferror(3)") and u["book"] == "mankier" for u in units)
    assert all(u["author"] == "Linux man-pages 6.13" and u["licence"].startswith("Linux man-pages project") for u in units)
    blob = "\n".join(u["text"] for u in units)
    assert "tests the error indicator" in blob and "int ferror(FILE *stream);" in blob
    assert "TL;DR" not in blob and "tldr.sh" not in blob and "Linux man-pages 6.13" not in blob      # CC BY block and footer cut
    assert _copy(units[0]["licence"]) == "no"


def test_man_other_upstream_never_flips_the_copy_flag_and_index_pages_are_skipped():
    other = MAN_HTML.replace(b"Linux man-pages 6.13", b"BSD MIT Apache Foo 1.0")
    u = man_page_units(other, "www.mankier.com/1/foo")[0]
    assert u["author"] == "BSD MIT Apache Foo 1.0" and _copy(u["licence"]) == "no" and "BSD" not in u["licence"]
    assert man_page_units(MAN_HTML, "www.mankier.com/package/ncurses") == []
    assert man_page_units(MAN_HTML, "_zim_static/x.js") == []
    assert man_page_units(MAN_HTML, "www.mankier.com/3p/printf") == []                          # POSIX Programmer's Manual: verbatim only
    assert man_page_units(MAN_HTML.replace(b"Linux man-pages 6.13", b"2017 IEEE/The Open Group POSIX Programmer's Manual"), "www.mankier.com/3/x") == []
    assert man_page_units(MAN_HTML, "www.mankier.com/8/httpd_selinux") == []
    dated = man_page_units(MAN_HTML.replace(b"2024-07-23 Linux man-pages 6.13", b"August 7, 2026"), "www.mankier.com/1/ssh-keygen")
    assert dated and dated[0]["author"] == "" and dated[0]["tags"].startswith("ssh-keygen man1")
    assert man_page_units(MAN_HTML.replace(b"2024-07-23 Linux man-pages 6.13", b"local"), "www.mankier.com/1/x")[0]["author"] == ""


def test_tree_never_follows_symlinks_and_honours_exclude(tmp_path):
    docs, secret = tmp_path / "docs", tmp_path / "host-secret.md"
    (docs / "de").mkdir(parents=True)
    (docs / "guide").mkdir()
    secret.write_text("# Secret\n\nthis host file must never reach a shard " * 3)
    (docs / "guide" / "intro.md").write_text("# Intro\n\nCoroutines are light-weight threads that you launch with launch builders.\n")
    (docs / "de" / "intro.md").write_text("# Einfuehrung\n\nKoroutinen sind leichte Threads.\n")
    (docs / "guide" / "link.md").symlink_to(secret)
    (docs / "linked-dir").symlink_to(tmp_path / "guide")
    got = [p.relative_to(docs).as_posix() for p in tree_files(str(docs))]
    assert got == ["de/intro.md", "guide/intro.md"]
    got = [p.relative_to(docs).as_posix() for p in tree_files(str(docs), exclude=r"^[a-z]{2}/")]
    assert got == ["guide/intro.md"]
    units = [u for _, us in iter_tree(str(docs), shard="ours", book="x", licence="Apache-2.0", url_base="https://e.test/b", exclude=r"^de/") for u in us]
    assert units and all("Secret" not in u["text"] for u in units) and units[0]["url_path"].startswith("https://e.test/b/guide/intro.md")


def test_mdx_components_are_dropped(tmp_path):
    (tmp_path / "start.mdx").write_text("---\ntitle: Start\n---\nimport { Steps } from '@astrojs/starlight/components';\n\n# Start\n\n<Steps>\n\n1. Install the Tauri CLI with `cargo install tauri-cli` before anything else.\n\n</Steps>\n")
    u = [u for _, us in iter_tree(str(tmp_path), shard="ours", book="tauri", licence="MIT", url_base="https://e.test") for u in us]
    assert u and "<Steps>" not in u[0]["text"] and "cargo install tauri-cli" in u[0]["text"]


def test_plan_points_trees_at_docs_folders_and_leaves_gradle_out(tmp_path):
    for d, sub in (("kmp-docs", "topics"), ("kotlin-docs", "docs/topics"), ("ktor-docs", "topics"), ("coroutines", "docs"),
                   ("tauri-docs", "src/content/docs"), ("compose-mp", ""), ("gradle", "platforms/documentation/docs/src/docs/userguide")):
        (tmp_path / d / sub).mkdir(parents=True, exist_ok=True)
    ours = {i["book"]: i for i in B.default_plan("", str(tmp_path))["shards"]["ours"]}
    assert set(ours) == {"kmp", "kotlin-lang", "ktor", "coroutines", "tauri", "compose-mp"}      # Gradle's user guide is CC BY-NC-SA 4.0
    assert ours["tauri"]["dir"].endswith("tauri-docs/src/content/docs") and ours["tauri"]["url"].endswith("/blob/v2/src/content/docs")
    assert ours["kmp"]["dir"].endswith("kmp-docs/topics") and "/blob/master/topics" in ours["kmp"]["url"]
    import re as _re
    ex = _re.compile(ours["tauri"]["exclude"])
    assert ex.search("de/start/index.mdx") and ex.search("zh-cn/x.mdx") and ex.search("about/trademark.md") and not ex.search("start/prerequisites.mdx")
    assert not ex.search("reference/config.mdx") and _re.compile(ours["kotlin-lang"]["exclude"]).search("slack-code-of-conduct.md")
    cm = _re.compile(ours["compose-mp"]["exclude"])
    assert not cm.search("CHANGELOG.md") and cm.search("README.md") and cm.search("CONTRIBUTING.md")
    assert all(i["licence"] in ("Apache-2.0", "MIT") and _copy(i["licence"]) == "ok" for i in ours.values())


def test_man_and_ours_end_to_end_attribution(tmp_path):
    docs = tmp_path / "kmp"
    docs.mkdir()
    (docs / "compose-test.md").write_text("# Compose Multiplatform testing\n\nUse runComposeUiTest to drive a composable without a device or emulator.\n")
    out = tmp_path / "idx"
    inputs = [{"type": "tree", "dir": str(docs), "shard": "ours", "book": "kmp", "licence": "Apache-2.0",
               "url": "https://github.com/JetBrains/kotlin-multiplatform-dev-docs/blob/master/topics"}]
    assert B.build_shard("ours", inputs, str(out), embedder=None, workers=1, log=lambda *_: None) == 0
    from docs_index.shard import ShardWriter
    w = ShardWriter(out, "man")
    for u in man_page_units(MAN_HTML, "www.mankier.com/3/ferror"):
        u["hash"] = "h"
        w.add(u, None)
    w.checkpoint("done")
    w.finalize({"family": "man", "books": ["mankier"], "embedder": None})
    idx = DocsIndex(out)
    r = idx.search("ferror stream error indicator", source="man")["results"][0]
    assert r["url"].startswith("https://www.mankier.com/3/ferror") and r["copy"] == "no" and "Linux man-pages" in r["author"]
    r = idx.search("runComposeUiTest composable", source="ours")["results"][0]
    assert r["copy"] == "ok" and r["licence"] == "Apache-2.0" and r["url"].startswith("https://github.com/JetBrains/kotlin-multiplatform-dev-docs")
