// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.text.MdEdit
import io.github.enricof64.eri.shared.text.MdEdit.LinePrefix
import io.github.enricof64.eri.shared.text.MdEditResult
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

class MdEditTest {
    @Test fun wrapTogglesAndPlacesTheCaret() {
        assertEquals(MdEditResult("a **b** c", 4, 5), MdEdit.wrap("a b c", 2, 3, "**"))
        assertEquals(MdEditResult("a b c", 2, 3), MdEdit.wrap("a **b** c", 4, 5, "**"))
        assertEquals(MdEditResult("a `` c", 3), MdEdit.wrap("a  c", 2, 2, "`"))
        assertEquals(MdEditResult("*it*", 1, 3), MdEdit.wrap("it", 0, 2, "*"))
        // italic does not eat the star of a bold
        assertEquals("***b***", MdEdit.wrap("**b**", 2, 3, "*").text)
    }

    @Test fun prefixesToggleOnEverySelectedLine() {
        assertEquals("- a\n- b", MdEdit.togglePrefix("a\nb", 0, 3, LinePrefix.Bullet).text)
        assertEquals("a\nb", MdEdit.togglePrefix("- a\n- b", 0, 7, LinePrefix.Bullet).text)
        assertEquals("- [ ] a", MdEdit.togglePrefix("- a", 0, 0, LinePrefix.Checklist).text)
        assertEquals("> a", MdEdit.togglePrefix("a", 1, 1, LinePrefix.Quote).text)
        assertEquals("1. a", MdEdit.togglePrefix("a", 0, 0, LinePrefix.Numbered).text)
        assertEquals("  - a", MdEdit.togglePrefix("  a", 2, 2, LinePrefix.Bullet).text)
    }

    @Test fun headingLevelsReplaceAndToggle() {
        assertEquals("## t", MdEdit.heading("t", 0, 0, 2).text)
        assertEquals("### t", MdEdit.heading("# t", 0, 0, 3).text)
        assertEquals("t", MdEdit.heading("## t", 0, 0, 2).text)
        assertEquals(1, MdEdit.nextHeadingLevel("plain", 2))
        assertEquals(2, MdEdit.nextHeadingLevel("# t", 2))
        assertEquals(3, MdEdit.nextHeadingLevel("## t", 2))
        assertEquals(3, MdEdit.nextHeadingLevel("### t", 2))
    }

    @Test fun codeBlockLinkAndWikilink() {
        assertEquals(MdEditResult("```\n```", 4), MdEdit.codeBlock("", 0, 0))
        val c = MdEdit.codeBlock("x = 1", 0, 5, "kotlin")
        assertEquals("```kotlin\nx = 1\n```", c.text)
        assertEquals("x = 1", c.text.substring(c.start, c.end))
        val l = MdEdit.link("see docs", 4, 8)
        assertEquals("see [docs](https://)", l.text)
        assertEquals("https://", l.text.substring(l.start, l.end))
        assertEquals(MdEditResult("a [[]]", 4), MdEdit.wikilink("a ", 2, 2))
    }

    @Test fun enterContinuesListsAndEndsThemOnAnEmptyItem() {
        assertEquals(MdEditResult("- a\n- ", 6), MdEdit.onNewline("- a\n", 4))
        assertEquals(MdEditResult("- [x] a\n- [ ] ", 14), MdEdit.onNewline("- [x] a\n", 8))
        assertEquals(MdEditResult("1. a\n2. ", 8), MdEdit.onNewline("1. a\n", 5))
        assertEquals(MdEditResult("  * a\n  * ", 10), MdEdit.onNewline("  * a\n", 6))
        assertEquals(MdEditResult("> q\n> ", 6), MdEdit.onNewline("> q\n", 4))
        // an empty item ends the list and keeps one blank line
        assertEquals(MdEditResult("- a\n\n", 4), MdEdit.onNewline("- a\n- \n", 7))
        assertEquals(MdEditResult("\n", 0), MdEdit.onNewline("1. \n", 4))
        assertNull(MdEdit.onNewline("plain\n", 6))
        assertNull(MdEdit.onNewline("abc", 3))
    }

    @Test fun indentAndOutdentKeepTheSelection() {
        assertEquals(MdEditResult("  - a", 4), MdEdit.indent("- a", 2, 2))
        assertEquals(MdEditResult("- a", 2), MdEdit.indent("  - a", 4, 4, outdent = true))
        val r = MdEdit.indent("- a\n- b", 0, 7)
        assertEquals("  - a\n  - b", r.text)
        assertEquals("- a\n- b", MdEdit.indent(r.text, r.start, r.end, outdent = true).text)
        assertEquals("a", MdEdit.indent("a", 0, 0, outdent = true).text)
    }
}

class EditHistoryTest {
    private fun r(t: String) = MdEditResult(t, t.length)

    @Test fun typingAWordIsOneStepAndToolbarActionsAreOwnSteps() {
        val h = io.github.enricof64.eri.shared.text.EditHistory(r(""))
        "abc".fold("") { acc, ch -> (acc + ch).also { h.record(r(it), typed = true) } }
        h.record(r("**abc**"), typed = false)
        assertEquals(r("abc"), h.undo())
        assertEquals(r(""), h.undo())
        assertNull(h.undo())
        assertEquals(r("abc"), h.redo())
        assertEquals(r("**abc**"), h.redo())
        assertNull(h.redo())
    }

    @Test fun aNewEditClearsRedoAndANewlineBreaksTheStep() {
        val h = io.github.enricof64.eri.shared.text.EditHistory(r(""))
        h.record(r("a"), true); h.record(r("a\n"), true); h.record(r("a\nb"), true)
        assertEquals(r("a"), h.undo())
        h.record(r("a\nz"), true)
        assertEquals(false, h.canRedo)
    }

    // the cases of `wiki-md-edit.test.mjs` (assetRef, insertImage, altFromName): the phones and the web write the same address
    @Test fun assetRefIsOneDotDotPerFolderWithEachSegmentEncoded() {
        assertEquals("_assets/uploads/2026-12/a.png", MdEdit.assetRef("page.md", "uploads/2026-12/a.png"))
        assertEquals("../_assets/uploads/2026-12/a%20b.png", MdEdit.assetRef("guide/page.md", "uploads/2026-12/a b.png"))
        assertEquals("../../_assets/uploads/x/%C3%A9.png", MdEdit.assetRef("a/b/_index.md", "uploads/x/\u00e9.png"))
        assertEquals("IMG 2041 final", MdEdit.altFromName("IMG_2041-final.PNG"))
        assertEquals("", MdEdit.altFromName(""))
    }

    @Test fun insertImageGivesThePictureALineOfItsOwn() {
        assertEquals(MdEditResult("![Disk front](_assets/a.png)\n", 29), MdEdit.insertImage("", 0, 0, "Disk [front]", "_assets/a.png"))
        assertEquals("before \n\n![x](_assets/a.png)\n\nafter", MdEdit.insertImage("before after", 7, 7, "x", "_assets/a.png").text)
        assertEquals("a\n![](_assets/a.png)\n\nb", MdEdit.insertImage("a\nb", 2, 2, "", "_assets/a.png").text)
    }
}
