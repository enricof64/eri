# SPDX-License-Identifier: AGPL-3.0-only
from datetime import date

from docs_index.licence import copy_flag, so_licence
from docs_index.textconv import best_window, chunk_text, html_to_text, split_markdown_sections, truncate_keep_code


def test_html_to_text_keeps_code_blocks_and_inline_code():
    t, text = html_to_text("<html><body><main><h1>Title</h1><p>Use <code>job.cancel()</code> now.</p>"
                           "<pre><code class='language-kotlin'>while (isActive) {\n  work()\n}</code></pre></main></body></html>")
    assert t == "Title"
    assert "`job.cancel()`" in text
    assert "```kotlin\nwhile (isActive) {\n  work()\n}\n```" in text


def test_chunker_never_splits_a_code_block_and_overlaps():
    code = "```py\n" + "\n".join(f"line_{i} = {i}" for i in range(60)) + "\n```"
    text = "Intro paragraph. " * 30 + "\n\n" + code + "\n\n" + "Tail paragraph. " * 40
    chunks = chunk_text(text, 800, 100)
    assert len(chunks) >= 3
    for c in chunks:
        assert c.count("```") % 2 == 0, "a chunk cut a fenced block in half"
    assert any("line_0 = 0" in c and "line_59 = 59" in c for c in chunks)


def test_truncate_closes_open_fence_or_drops_empty_one():
    s = "text before\n\n```\n" + "x = 1\n" * 100 + "```"
    out = truncate_keep_code(s, 120)
    assert out.count("```") % 2 == 0
    assert truncate_keep_code("abc " * 50 + "\n```\n" + "y" * 400 + "\n```", 205).count("```") % 2 == 0


def test_excerpt_window_is_capped_and_prefers_query_terms():
    filler = "Nothing relevant here at all. " * 40
    hit = "Use ensureActive() inside the loop so cancellation is cooperative."
    ex = best_window(filler + "\n\n" + hit + "\n\n" + filler, ["ensureactive", "cancellation"], 550)
    assert len(ex) <= 550 and "ensureActive" in ex


def test_excerpt_caps_code_to_eight_lines():
    code = "```\n" + "\n".join(f"l{i}" for i in range(30)) + "\n```"
    ex = best_window(code, ["l1"], 550)
    assert ex.count("\n") <= 11 and ex.rstrip().endswith("```")


def test_markdown_sections_respect_fences():
    md = "# A\ntext\n```\n# not a heading\n```\n## B\nmore"
    secs = list(split_markdown_sections(md))
    assert [p for p, _ in secs] == [["A"], ["A", "B"]]
    assert "# not a heading" in secs[0][1]


def test_so_licence_cutoff_is_the_stack_exchange_rule():
    assert so_licence(date(2018, 5, 1)) == "CC BY-SA 3.0"
    assert so_licence(date(2018, 5, 2)) == "CC BY-SA 4.0"
    assert so_licence(None) == "CC BY-SA 3.0"          # unknown date -> the stricter licence


def test_copy_flags_are_conservative():
    assert copy_flag("Apache-2.0") == "ok" and copy_flag("MIT") == "ok" and copy_flag("CC0 / Public domain") == "ok"
    assert copy_flag("CC BY-SA 4.0") == "ask" and copy_flag("CC BY 4.0") == "ask"
    assert copy_flag("IETF Trust (copy with notice)") == "ask"
    for lic in ("CC BY-SA 3.0", "CC BY-SA 2.5", "proprietary", "unknown", "", None, "GPL-2.0 (docs)", "something odd"):
        assert copy_flag(lic) == "no", lic
