// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.code.CodeFold
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue
import kotlin.test.Test

/** SPEC §148: what the Code session folds on a small screen and with the keyboard open. */
class CodeFoldTest {
    @Test fun narrowIsUnder600dp() {
        assertTrue(CodeFold.narrow(412)) // a foldable's cover screen
        assertTrue(CodeFold.narrow(599))
        assertFalse(CodeFold.narrow(600))
        assertFalse(CodeFold.narrow(840)) // the inner screen
    }

    @Test fun foldedByDefaultOnlyOnANarrowWindow() {
        assertFalse(CodeFold.State().open(narrow = true, imeVisible = false))
        assertTrue(CodeFold.State().open(narrow = false, imeVisible = false))
    }

    @Test fun theKeyboardFoldsEverything() {
        assertFalse(CodeFold.State().open(narrow = false, imeVisible = true))
        assertFalse(CodeFold.State(userChoice = true).open(narrow = true, imeVisible = true))
        assertFalse(CodeFold.State(userChoice = true).open(narrow = false, imeVisible = true))
    }

    @Test fun aTapOpensOnANarrowWindowAndStays() {
        val s = CodeFold.toggle(CodeFold.State(), narrow = true, imeVisible = false)
        assertEquals(CodeFold.State(userChoice = true), s)
        assertTrue(s.open(narrow = true, imeVisible = false))
        // and a second tap folds again
        assertFalse(CodeFold.toggle(s, narrow = true, imeVisible = false).open(narrow = true, imeVisible = false))
    }

    @Test fun theChoiceComesBackWhenTheKeyboardCloses() {
        val opened = CodeFold.State(userChoice = true)
        assertFalse(opened.open(narrow = true, imeVisible = true))
        assertTrue(CodeFold.imeClosed(opened).open(narrow = true, imeVisible = false))
    }

    @Test fun openingWhileTypingLastsUntilTheKeyboardCloses() {
        val typing = CodeFold.toggle(CodeFold.State(), narrow = true, imeVisible = true)
        assertTrue(typing.open(narrow = true, imeVisible = true))
        // the user's choice with the keyboard closed is untouched
        assertEquals(null, typing.userChoice)
        val closed = CodeFold.imeClosed(typing)
        assertFalse(closed.open(narrow = true, imeVisible = false))
        // the next keyboard folds again
        assertFalse(closed.open(narrow = true, imeVisible = true))
    }

    @Test fun aWideWindowFoldedByTheUserStaysFolded() {
        val s = CodeFold.toggle(CodeFold.State(), narrow = false, imeVisible = false)
        assertFalse(s.open(narrow = false, imeVisible = false))
    }
}
