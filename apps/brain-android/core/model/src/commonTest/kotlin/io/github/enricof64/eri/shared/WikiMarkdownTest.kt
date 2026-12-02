// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.text.CodeHighlight
import io.github.enricof64.eri.shared.text.CodeKind
import io.github.enricof64.eri.shared.text.Inline
import io.github.enricof64.eri.shared.text.InlineMarkdown
import io.github.enricof64.eri.shared.text.MdBlock
import io.github.enricof64.eri.shared.text.parseWikiMarkdown
import io.github.enricof64.eri.shared.text.stripFrontMatter
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertIs
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** The renderer samples that failed on the owner's phone (the «influencer-crm» page) and the rest of the Markdown contract. */
class WikiMarkdownTest {
    @Test fun codeInsideBoldIsParsedNotShownWithBackticks() {
        val n = InlineMarkdown.parse("**Unknown is `null`, never `0`.**")
        val strong = assertIs<Inline.Strong>(n.single())
        assertEquals(
            listOf(Inline.Text("Unknown is "), Inline.Code("null"), Inline.Text(", never "), Inline.Code("0"), Inline.Text(".")),
            strong.children,
        )
        assertEquals("Unknown is null, never 0.", InlineMarkdown.plain(n))
        assertFalse('`' in InlineMarkdown.plain(n))
    }

    @Test fun emphasisNestsInAndAroundOtherSpans() {
        val a = InlineMarkdown.parse("*see **this** and `x`*")
        val em = assertIs<Inline.Em>(a.single())
        assertTrue(em.children.any { it is Inline.Strong })
        assertTrue(em.children.any { it is Inline.Code })
        val b = InlineMarkdown.parse("~~old `v1` value~~")
        assertTrue(assertIs<Inline.Strike>(b.single()).children.any { it is Inline.Code })
        val c = InlineMarkdown.parse("[**the `docs`**](https://example.com/a_(b))")
        val link = assertIs<Inline.Link>(c.single())
        assertEquals("https://example.com/a_(b)", link.url)
        assertIs<Inline.Strong>(link.children.single())
        val d = InlineMarkdown.parse("***both***")
        assertIs<Inline.Em>(assertIs<Inline.Strong>(d.single()).children.single())
    }

    @Test fun codeSpansStayLiteral() {
        assertEquals(listOf(Inline.Code("**not bold** and _x_")), InlineMarkdown.parse("`**not bold** and _x_`"))
        assertEquals(listOf(Inline.Code("a`b")), InlineMarkdown.parse("``a`b``"))
        // an unclosed marker is plain text, never swallows the rest
        assertEquals("a ** b and `c", InlineMarkdown.plain("a ** b and `c"))
        assertEquals("snake_case_name and 2x", InlineMarkdown.plain("snake_case_name and 2x"))
    }

    @Test fun wikilinksFootnotesAndImages() {
        val n = InlineMarkdown.parse("see [^1] and ![diagram](a/b.png) then [Page](https://wiki.invalid/p/pg_1)")
        assertTrue(n.any { it is Inline.FootnoteRef && it.label == "1" })
        assertTrue(n.any { it is Inline.Image && it.url == "a/b.png" && it.alt == "diagram" })
        assertTrue(n.any { it is Inline.Link && it.url.endsWith("pg_1") })
        assertEquals("https://example.com/x", (InlineMarkdown.parse("go to https://example.com/x.").first { it is Inline.Link } as Inline.Link).url)
    }

    @Test fun taskListsCalloutsRuleAndFootnotes() {
        val md = """
            - [ ] open item
            - [x] done item
              - [X] nested done

            > [!warning] Careful
            > this erases data
            > twice

            > plain quote
            > second line

            * * *

            Text with a note[^a].

            [^a]: The note.
        """.trimIndent()
        val b = parseWikiMarkdown(md)
        assertEquals(MdBlock.Bullet("open item", checked = false), b[0])
        assertEquals(MdBlock.Bullet("done item", checked = true), b[1])
        assertEquals(MdBlock.Bullet("nested done", depth = 1, checked = true), b[2])
        assertEquals(MdBlock.Callout("warning", "Careful", "this erases data\ntwice"), b[3])
        assertEquals(MdBlock.Quote("plain quote\nsecond line"), b[4])
        assertEquals(MdBlock.Rule, b[5])
        assertEquals(MdBlock.Para("Text with a note[^a]."), b[6])
        assertEquals(MdBlock.Footnotes(listOf("a" to "The note.")), b[7])
        assertEquals(8, b.size)
    }

    @Test fun frontMatterIsHiddenButARuleIsNot() {
        val md = "---\ntitle: influencer-crm\ntags:\n  - a\n  - b\nupdated: 2026-01-01\n---\n# Heading\n\ntext"
        assertEquals("# Heading\n\ntext", stripFrontMatter(md))
        assertEquals(MdBlock.Heading(1, "Heading"), parseWikiMarkdown(md).first())
        // a horizontal rule at the top of a page is not front matter
        val rule = "---\nSome prose between rules\n---\nmore"
        assertEquals(rule, stripFrontMatter(rule))
    }

    @Test fun standaloneImageIsABlockAndTabsNestLists() {
        val b = parseWikiMarkdown("![shot](assets/shot.png)\n\n- a\n\t- b\n\t\t- c\n- d")
        assertEquals(MdBlock.Image("shot", "assets/shot.png"), b[0])
        assertEquals(listOf(0, 1, 2, 0), b.drop(1).map { (it as MdBlock.Bullet).depth })
    }

    @Test fun headingKeepsItsOwnHashAtTheEnd() {
        assertEquals(MdBlock.Heading(2, "C#"), parseWikiMarkdown("## C#").single())
        assertEquals(MdBlock.Heading(2, "Closed"), parseWikiMarkdown("## Closed ##").single())
    }

    @Test fun fencesKeepTheLanguageAndLongerFences() {
        val b = parseWikiMarkdown("````md\n```kotlin\nval x = 1\n```\n````\n~~~sh\nls\n~~~")
        assertEquals(MdBlock.Code("```kotlin\nval x = 1\n```", "md"), b[0])
        assertEquals(MdBlock.Code("ls", "sh"), b[1])
    }

    // ── highlighter ──────────────────────────────────────────────────────────

    private fun kinds(code: String, lang: String): List<Pair<String, CodeKind>> =
        CodeHighlight.tokens(code, lang).map { code.substring(it.start, it.end) to it.kind }

    @Test fun highlightsTheCommonLanguages() {
        assertTrue("fun" to CodeKind.Keyword in kinds("fun main() { val s = \"hi\" // c\n}", "kotlin"))
        assertTrue("\"hi\"" to CodeKind.Str in kinds("fun main() { val s = \"hi\" // c\n}", "kotlin"))
        assertTrue("// c" to CodeKind.Comment in kinds("val s = 1 // c", "kotlin"))
        assertTrue("guard" to CodeKind.Keyword in kinds("guard let x = y else { return }", "swift"))
        assertTrue("const" to CodeKind.Keyword in kinds("const a = `t` + 3", "ts"))
        assertTrue("# note" to CodeKind.Comment in kinds("def f():\n  return 1  # note", "python"))
        assertTrue("\"name\"" to CodeKind.Property in kinds("{\"name\": \"x\", \"n\": 3, \"ok\": true}", "json"))
        assertTrue("true" to CodeKind.Keyword in kinds("{\"ok\": true}", "json"))
        assertTrue("name" to CodeKind.Property in kinds("name: x\nlist:\n  - a", "yaml"))
        assertTrue("echo" to CodeKind.Keyword in kinds("echo \"hi\" # c", "bash"))
        assertTrue("select" to CodeKind.Keyword in kinds("SELECT a FROM t", "sql").map { it.first.lowercase() to it.second })
        assertTrue("<div" to CodeKind.Tag in kinds("<div class=\"a\">x</div>", "html"))
        assertTrue("class" to CodeKind.Property in kinds("<div class=\"a\">x</div>", "html"))
        assertTrue("color" to CodeKind.Property in kinds("a { color: red; }", "css"))
        assertTrue("# Title" to CodeKind.Heading in kinds("# Title\ntext", "markdown"))
    }

    @Test fun unknownLanguageAndGarbageNeverThrow() {
        assertTrue(CodeHighlight.tokens("anything", null).isEmpty())
        assertTrue(CodeHighlight.tokens("anything", "brainfuck").isEmpty())
        assertNull(CodeHighlight.tokens("\"unterminated", "kotlin").firstOrNull { it.end > "\"unterminated".length })
        assertTrue(CodeHighlight.supports("TypeScript".lowercase()) && !CodeHighlight.supports("brainfuck"))
    }

    @Test fun aPictureInsideASentenceOrAListItemBecomesABlockOfItsOwn() {
        val b = io.github.enricof64.eri.shared.text.parseWikiMarkdown("Press the button ![](../_assets/a.png) then wait.\n\n- Step ![x](../_assets/b.png)\n\n![](../_assets/c.png)\nCaption under it")
        val img = b.filterIsInstance<io.github.enricof64.eri.shared.text.MdBlock.Image>()
        assertEquals(listOf("../_assets/a.png", "../_assets/b.png", "../_assets/c.png"), img.map { it.url })
        assertEquals("Press the button", (b[0] as io.github.enricof64.eri.shared.text.MdBlock.Para).text)
        assertEquals("then wait.", (b[2] as io.github.enricof64.eri.shared.text.MdBlock.Para).text)
        assertEquals("Step", (b[3] as io.github.enricof64.eri.shared.text.MdBlock.Bullet).text)
        assertEquals("Caption under it", (b.last() as io.github.enricof64.eri.shared.text.MdBlock.Para).text)
    }
}
