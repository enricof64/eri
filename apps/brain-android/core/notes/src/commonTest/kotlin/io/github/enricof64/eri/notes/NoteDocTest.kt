// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.notes

import io.github.enricof64.eri.notes.ui.NoteDoc
import io.github.enricof64.eri.notes.ui.NoteDoc.Cursor
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertIs
import kotlin.test.assertNull

class NoteDocTest {
    @Test fun titleAndBodyRoundTrip() {
        for (c in listOf("", "Title", "# Title", "## T\n\nBody\n- [ ] a", "T\nB", "\nonly body", "T\n\n\n  x\n")) {
            assertEquals(c, NoteDoc.join(NoteDoc.split(c)), c)
        }
        val p = NoteDoc.split("# Groceries\n\n- [ ] eggs")
        assertEquals("# ", p.prefix)
        assertEquals("Groceries", p.title)
        assertEquals("- [ ] eggs", p.body)
    }

    @Test fun editingTitleKeepsHeadingAndBody() {
        val c = "# Old\n\nbody"
        assertEquals("# New\n\nbody", NoteDoc.withTitle(c, "New").first)
        // Enter in the title: the rest goes to the top of the body
        val (moved, rest) = NoteDoc.withTitle(c, "Ne\nw")
        assertEquals("# Ne\n\nw\nbody", moved)
        assertEquals("w", rest)
        assertEquals("Title\nfirst", NoteDoc.withBody("Title", "first"))
        assertEquals("", NoteDoc.withTitle("# T", "").first)
        assertEquals("\nbody", NoteDoc.withTitle("T\nbody", "").first)
    }

    @Test fun blocksSplitTextChecksAndImages() {
        val b = NoteDoc.blocks("intro\nmore\n- [ ] a\n  * [x] b\n![](.attachments.1/x.png)\nend")
        assertEquals(5, b.size)
        assertEquals(NoteDoc.Text(0, "intro\nmore"), b[0])
        val a = assertIs<NoteDoc.Check>(b[1])
        assertEquals("- [ ] ", a.lead)
        assertEquals(false, a.checked)
        val bb = assertIs<NoteDoc.Check>(b[2])
        assertEquals(true, bb.checked)
        assertEquals(1, bb.depth)
        assertEquals(".attachments.1/x.png", assertIs<NoteDoc.Image>(b[3]).path)
        assertEquals(NoteDoc.Text(5, "end"), b[4])
        assertEquals(listOf(NoteDoc.Text(0, "")), NoteDoc.blocks(""))
    }

    @Test fun typingInTextBlockMovesCursor() {
        val body = "a\n- [ ] x\nline1\nline2"
        val t = NoteDoc.blocks(body)[2] as NoteDoc.Text
        val e = NoteDoc.editText(body, t, "line1\nnew\nline2", 9)
        assertEquals("a\n- [ ] x\nline1\nnew\nline2", e.body)
        assertEquals(Cursor(3, 3), e.cursor)
        // typing «- [ ] » makes the line an item: the cursor follows into its field
        val e2 = NoteDoc.editText(body, t, "- [ ] line1\nline2", 6)
        val blocks = NoteDoc.blocks(e2.body)
        assertEquals(2 to 0, NoteDoc.locate(blocks, e2.cursor))
        assertIs<NoteDoc.Check>(blocks[2])
    }

    @Test fun enterInItemMakesNewItemAndEmptyEnterEndsList() {
        val body = "- [x] milk\nafter"
        val c = NoteDoc.blocks(body)[0] as NoteDoc.Check
        val e = NoteDoc.editCheck(body, c, "mi\nlk", 3)
        assertEquals("- [x] mi\n- [ ] lk\nafter", e.body)
        assertEquals(Cursor(1, 6), e.cursor)
        val empty = NoteDoc.blocks("- [ ] ")[0] as NoteDoc.Check
        assertEquals("", NoteDoc.editCheck("- [ ] ", empty, "\n", 1).body)
        val plain = NoteDoc.editCheck(body, c, "milks", 5)
        assertEquals("- [x] milks\nafter", plain.body)
        assertEquals(Cursor(0, 11), plain.cursor)
    }

    @Test fun toggleAndBackspace() {
        val body = "- [ ] a\n- [x] b\ntext"
        val bs = NoteDoc.blocks(body)
        assertEquals("- [x] a\n- [x] b\ntext", NoteDoc.toggleCheck(body, bs[0] as NoteDoc.Check))
        assertEquals("- [ ] a\n- [ ] b\ntext", NoteDoc.toggleCheck(body, bs[1] as NoteDoc.Check))
        assertEquals(NoteDoc.Edit("- [ ] a\nb\ntext", Cursor(1, 0)), NoteDoc.backspaceAtStart(body, bs[1]))
        assertEquals(NoteDoc.Edit("- [ ] a\n- [x] btext", Cursor(1, 7)), NoteDoc.backspaceAtStart(body, bs[2]))
        assertNull(NoteDoc.backspaceAtStart("only", NoteDoc.blocks("only")[0]))
    }

    @Test fun formatPill() {
        assertEquals(NoteDoc.Edit("- [ ] buy", Cursor(0, 9)), NoteDoc.toggleChecklist("buy", Cursor(0, 3)))
        assertEquals(NoteDoc.Edit("buy", Cursor(0, 1)), NoteDoc.toggleChecklist("- [ ] buy", Cursor(0, 7)))
        assertEquals(NoteDoc.Edit("- [ ] buy", Cursor(0, 7)), NoteDoc.toggleChecklist("- buy", Cursor(0, 3)))
        assertEquals(NoteDoc.Edit("x\n- buy", Cursor(1, 2)), NoteDoc.toggleBullet("x\nbuy", Cursor(1, 0)))
        assertEquals(NoteDoc.Edit("buy", Cursor(0, 0)), NoteDoc.toggleBullet("- buy", Cursor(0, 1)))
        assertEquals(NoteDoc.Edit("- buy", Cursor(0, 3)), NoteDoc.toggleBullet("- [x] buy", Cursor(0, 7)))
        assertEquals(Triple("a **b** c", 4, 5), NoteDoc.bold("a b c", 2, 3))
        assertEquals(Triple("a b c", 2, 3), NoteDoc.bold("a **b** c", 4, 5))
        assertEquals(Triple("ab****", 4, 4), NoteDoc.bold("ab", 2, 2))
    }

    // Ticket #47: headings 1-3 / Normale, and inline code, on the format pill.
    @Test fun headingLevelsAndNormal() {
        assertEquals(NoteDoc.Edit("# Groceries", Cursor(0, 2)), NoteDoc.toggleHeading("Groceries", Cursor(0, 0), 1))
        assertEquals(NoteDoc.Edit("## Groceries", Cursor(0, 3)), NoteDoc.toggleHeading("Groceries", Cursor(0, 0), 2))
        assertEquals(NoteDoc.Edit("### Groceries", Cursor(0, 4)), NoteDoc.toggleHeading("Groceries", Cursor(0, 0), 3))
        // tapping the level already applied reverts to plain text
        assertEquals(NoteDoc.Edit("Groceries", Cursor(0, 0)), NoteDoc.toggleHeading("# Groceries", Cursor(0, 2), 1))
        // a different level replaces the existing one (not stacked)
        assertEquals(NoteDoc.Edit("## Groceries", Cursor(0, 3)), NoteDoc.toggleHeading("# Groceries", Cursor(0, 2), 2))
        // «Normale» (level 0) always strips any heading mark
        assertEquals(NoteDoc.Edit("Groceries", Cursor(0, 0)), NoteDoc.toggleHeading("### Groceries", Cursor(0, 4), 0))
        assertEquals(NoteDoc.Edit("Groceries", Cursor(0, 0)), NoteDoc.toggleHeading("Groceries", Cursor(0, 0), 0))
    }

    @Test fun inlineCodeAroundSelection() {
        assertEquals(Triple("a `b` c", 3, 4), NoteDoc.code("a b c", 2, 3))
        assertEquals(Triple("a b c", 2, 3), NoteDoc.code("a `b` c", 3, 4))
        assertEquals(Triple("ab``", 3, 3), NoteDoc.code("ab", 2, 2))
    }

    @Test fun codeBlockInsertedWithCursorOnTheEmptyLine() {
        val e = NoteDoc.insertCodeBlock("a\nb", Cursor(0, 1))
        assertEquals("a\n```\n\n```\nb", e.body)
        assertEquals(Cursor(2, 0), e.cursor)
        val empty = NoteDoc.insertCodeBlock("", null)
        assertEquals("```\n\n```", empty.body)
        assertEquals(Cursor(1, 0), empty.cursor)
    }

    @Test fun insertLinesAndLocate() {
        val e = NoteDoc.insertLinesAfter("a\nb", Cursor(0, 1), listOf("![](.attachments.2/p.png)"))
        assertEquals("a\n![](.attachments.2/p.png)\nb", e.body)
        val blocks = NoteDoc.blocks(e.body)
        // the cursor on an image line goes to the next field
        assertEquals(2 to 0, NoteDoc.locate(blocks, e.cursor))
        assertEquals(NoteDoc.Edit("x", Cursor(0, 1)), NoteDoc.insertLinesAfter("", null, listOf("x")))
        assertEquals(Cursor(2, 1), NoteDoc.cursorOf(NoteDoc.Text(1, "ab\ncd"), 4))
        assertEquals(0 to 4, NoteDoc.locate(listOf(NoteDoc.Text(0, "ab\ncd")), Cursor(1, 1)))
    }
}
