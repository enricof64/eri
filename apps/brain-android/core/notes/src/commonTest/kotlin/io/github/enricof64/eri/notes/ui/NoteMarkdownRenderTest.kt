// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.notes.ui

import androidx.compose.ui.text.font.FontWeight
import io.github.enricof64.eri.shared.text.MdBlock
import io.github.enricof64.eri.shared.text.parseWikiMarkdown
import io.github.enricof64.eri.ui.theme.DarkPalette
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertIs
import kotlin.test.assertTrue

/**
 * A note's Markdown must read as a heading, a list and bold text on every platform (the editor's light styling and the preview).
 * Runs on the JVM and on the iOS simulator: Kotlin/Native regexes are not the JVM's, and the iOS QA of 2026-12-28 first read a
 * dimmed «##» as «raw text».
 */
class NoteMarkdownRenderTest {
    private val body = "## Packing\n- [x] Passport\n- [ ] Charger\n\nSee **the list** twice.\n"

    @Test fun previewParsesTheHeadingAndTheParagraph() {
        val blocks = parseWikiMarkdown("## Packing\n\nSee **the list** twice.\n")
        assertEquals(MdBlock.Heading(2, "Packing"), blocks.first())
        assertIs<MdBlock.Para>(blocks[1])
    }

    @Test fun editorSplitsTheNoteIntoTextAndChecklistBlocks() {
        val blocks = NoteDoc.blocks(body)
        assertEquals("## Packing", assertIs<NoteDoc.Text>(blocks[0]).text)
        assertEquals(listOf(true, false), blocks.filterIsInstance<NoteDoc.Check>().map { it.checked })
    }

    @Test fun editorStylesAHeadingLineAndDimsItsMarks() {
        val styled = MarkdownLite(DarkPalette).style("## Packing")
        val heading = styled.spanStyles.filter { it.item.fontWeight == FontWeight.SemiBold }
        assertTrue(heading.any { it.start == 0 && it.end == "## Packing".length }, "the heading line is semibold: ${styled.spanStyles}")
        val marks = styled.spanStyles.filter { it.item.color == DarkPalette.t3 }
        assertTrue(marks.any { it.start == 0 && it.end == 2 }, "the «##» marks are dimmed: ${styled.spanStyles}")
        assertEquals("## Packing", styled.text)
    }

    @Test fun editorStylesBoldAndDrawsBullets() {
        val styled = MarkdownLite(DarkPalette).style("a **bold** word\n- item")
        assertTrue(styled.spanStyles.any { it.item.fontWeight == FontWeight.SemiBold && it.start == 2 && it.end == 10 })
        assertEquals("a **bold** word\n• item", styled.text)
    }
}
