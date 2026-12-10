// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.SpanStyle
import io.github.enricof64.eri.chat.voice.ComposerVoice
import io.github.enricof64.eri.chat.voice.DictationInsertion
import io.github.enricof64.eri.chat.voice.PrimaryAction
import io.github.enricof64.eri.chat.voice.TentativeSuffix
import kotlin.test.Test
import kotlin.test.assertEquals

/** Dictation while typing: the mic stays, and the words land at the cursor without touching what was typed. */
class DictationInsertionTest {
    private fun ins(text: String, at: Int, said: String) = DictationInsertion.insert(text, at, said)

    @Test fun micStaysWithEmptyAndNonEmptyText() {
        for (text in listOf("", "  ", "ciao", "ciao\nmondo")) {
            val p = ComposerVoice.primary(text, hasAttachments = false, busy = false, voiceChatOffered = true)
            // whatever the big button is, the mic is offered whenever the platform has dictation
            assertEquals(true, ComposerVoice.micVisible(showDictation = true), text)
            assertEquals(false, ComposerVoice.micVisible(showDictation = false), text)
            assertEquals(text.isNotBlank(), p.action == PrimaryAction.SEND && p.enabled)
        }
    }

    @Test fun appendsAtTheEnd() {
        val r = ins("Scrivi a Bianca", 15, "ciao")
        assertEquals("Scrivi a Bianca ciao", r.text)
        assertEquals(20, r.cursor)
    }

    @Test fun insertsInTheMiddleWithSpaces() {
        val r = ins("ab cd", 2, "xy")
        assertEquals("ab xy cd", r.text)
        assertEquals(5, r.cursor)
        val r2 = ins("abcd", 2, "xy")
        assertEquals("ab xy cd", r2.text)
        assertEquals(5, r2.cursor)
    }

    @Test fun insertsAtTheStart() {
        val r = ins("world", 0, "hello")
        assertEquals("hello world", r.text)
        assertEquals(5, r.cursor)
    }

    @Test fun noExtraSpaceNextToSpacesOrNewlines() {
        assertEquals("ab xy", ins("ab ", 3, "xy").text)
        assertEquals("ab\nxy", ins("ab\n", 3, "xy").text)
        assertEquals("ab xy\ncd", ins("ab \ncd", 3, "xy").text)
        assertEquals("xy ab", ins(" ab", 0, "xy").text) // the space already there is the separator
        assertEquals("one\nxy\ntwo", ins("one\n\ntwo", 4, "xy").text)
    }

    @Test fun emptyOrBlankTranscriptChangesNothing() {
        assertEquals("abc", ins("abc", 1, "").text)
        assertEquals("abc", ins("abc", 1, "   ").text)
        assertEquals(1, ins("abc", 1, " ").cursor)
    }

    @Test fun transcriptIsTrimmedAndEmptyFieldTakesItAsIs() {
        val r = ins("", 0, "  hello  ")
        assertEquals("hello", r.text)
        assertEquals(5, r.cursor)
    }

    @Test fun multiLineKeepsEveryLine() {
        val r = ins("line one\nline two", 8, "added")
        assertEquals("line one added\nline two", r.text)
        assertEquals(14, r.cursor)
    }

    @Test fun pointFollowsTheSelectionOnlyWhileFocused() {
        assertEquals(3, DictationInsertion.point("abcdef", 3, 3, focused = true))
        assertEquals(5, DictationInsertion.point("abcdef", 1, 5, focused = true)) // a selected range is kept, words go after it
        assertEquals(5, DictationInsertion.point("abcdef", 5, 1, focused = true)) // reversed selection
        assertEquals(6, DictationInsertion.point("abcdef", 3, 3, focused = false))
        assertEquals(6, DictationInsertion.point("abcdef", 90, 90, focused = true))
        assertEquals(0, DictationInsertion.point("abcdef", -4, -4, focused = true))
    }

    @Test fun selectedRangeIsNotReplaced() {
        val at = DictationInsertion.point("keep this word", 5, 9, focused = true)
        assertEquals("keep this said word", ins("keep this word", at, "said").text)
    }

    @Test fun outOfRangeAtIsClamped() {
        assertEquals("ab xy", ins("ab", 99, "xy").text)
        assertEquals("xy ab", ins("ab", -3, "xy").text)
    }

    @Test fun tentativeIsDrawnWhereTheFinalWillLand() {
        val style = SpanStyle()
        val t = TentativeSuffix("xy", style, at = 2).filter(AnnotatedString("abcd"))
        assertEquals("ab xy cd", t.text.text)
        assertEquals(ins("abcd", 2, "xy").text, t.text.text)
        // the cursor stays before the muted words
        assertEquals(2, t.offsetMapping.originalToTransformed(2))
        assertEquals(7, t.offsetMapping.originalToTransformed(3))
        assertEquals(2, t.offsetMapping.transformedToOriginal(4))
        assertEquals(3, t.offsetMapping.transformedToOriginal(7))
        // default (no cursor): at the end, as before
        assertEquals("abcd xy", TentativeSuffix("xy", style).filter(AnnotatedString("abcd")).text.text)
    }
}
