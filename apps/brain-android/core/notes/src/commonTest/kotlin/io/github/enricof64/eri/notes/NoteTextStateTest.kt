// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.notes

import androidx.compose.ui.text.TextRange
import androidx.compose.ui.text.input.TextFieldValue
import io.github.enricof64.eri.notes.ui.NoteDoc
import io.github.enricof64.eri.notes.ui.NoteTextState
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

class NoteTextStateTest {
    @Test fun enterOnAnEmptyItemLeavesTheListAndKeepsTheCursor() {
        val s = NoteTextState("Shopping\n- [ ] milk\n- [ ] ") {}
        val i = s.blocks.indexOfLast { it is NoteDoc.Check }
        assertTrue(s.blocks[i].text.isEmpty())
        s.onBlock(i, TextFieldValue("", TextRange(0)))   // the field gets focus (cursor in it)
        val token = s.focusToken
        s.onBlock(i, TextFieldValue("\n", TextRange(1)))   // Enter
        val j = s.focusTarget
        assertTrue(s.blocks[j] is NoteDoc.Text, "the empty item became a paragraph")
        // another text field draws it now: it must be focused, or the keyboard types into nothing
        assertEquals(token + 1, s.focusToken)
        assertEquals(j, s.active?.index)
    }

    @Test fun plainTypingDoesNotMoveTheFocus() {
        val s = NoteTextState("Title\nbody") {}
        val i = s.blocks.indexOfFirst { it is NoteDoc.Text }
        val token = s.focusToken
        s.onBlock(i, TextFieldValue("body!", TextRange(5)))
        assertEquals(token, s.focusToken)
        assertEquals("body!", s.active?.value?.text)
    }

    @Test fun enterInAnItemFocusesTheNewItem() {
        val s = NoteTextState("Shopping\n- [ ] milk") {}
        val i = s.blocks.indexOfFirst { it is NoteDoc.Check }
        val token = s.focusToken
        s.onBlock(i, TextFieldValue("milk\n", TextRange(5)))
        assertEquals(token + 1, s.focusToken)
        assertEquals(i + 1, s.focusTarget)
        assertTrue(s.blocks[i + 1] is NoteDoc.Check)
    }

    // Ticket #47: the format pill's heading levels, inline code and code block, with nothing focused
    // (the format pill acts on the last field, as [bold] already does).
    @Test fun headingWithNothingFocusedActsOnTheLastLine() {
        var changed: String? = null
        val s = NoteTextState("Title\nGroceries") { changed = it }
        s.heading(2)
        assertEquals("Title\n## Groceries", s.content)
        assertEquals("Title\n## Groceries", changed)
        // tapping the same level again (still the last field) reverts to plain text
        s.heading(2)
        assertEquals("Title\nGroceries", s.content)
    }

    @Test fun codeInlineWithNothingFocusedActsOnTheLastField() {
        // like [NoteTextState.bold] with nothing selected: empty marks appended, ready to type inside.
        val s = NoteTextState("Title\nhello", {})
        s.code()
        assertEquals("Title\nhello``", s.content)
    }

    @Test fun codeBlockInsertsAFenceAfterTheLastLine() {
        val s = NoteTextState("Title\nhello", {})
        s.codeBlock()
        assertEquals("Title\nhello\n```\n\n```", s.content)
    }
}
