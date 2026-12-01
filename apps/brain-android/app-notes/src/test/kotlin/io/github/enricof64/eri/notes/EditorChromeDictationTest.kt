// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.notes

import io.github.enricof64.eri.notes.ui.NoteTextState
import io.github.enricof64.eri.notes.ui.noteDictationUi
import io.github.enricof64.eri.shared.assist.voice.DictationPhase
import io.github.enricof64.eri.shared.assist.voice.DictationSession
import io.github.enricof64.eri.shared.assist.voice.DictationState
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/**
 * Ticket #44: [noteDictationUi] is what decides `View.keepScreenOn`
 * (via [io.github.enricof64.eri.notes.ui.NoteDictationUi.recording]) and what the
 * live partial shown to the user is. Pure, so it is tested without Compose or
 * a real microphone.
 */
class EditorChromeDictationTest {
    @Test fun recordingKeepsTheScreenOnAndShowsThePartial() {
        val ui = noteDictationUi(DictationState(phase = DictationPhase.RECORDING, partial = "stavo dicendo")) {}
        // this is exactly what the editor passes to keepScreenOn (EditorChrome.recording)
        assertTrue(ui.recording, "the screen must stay on while recording")
        assertFalse(ui.transcribing)
        assertEquals("stavo dicendo", ui.partial)
    }

    @Test fun idleAndTranscribingDoNotKeepTheScreenOn() {
        assertFalse(noteDictationUi(DictationState(phase = DictationPhase.IDLE)) {}.recording)
        val transcribing = noteDictationUi(DictationState(phase = DictationPhase.TRANSCRIBING)) {}
        assertFalse(transcribing.recording)
        assertTrue(transcribing.transcribing)
    }

    // Ticket #44 (SPEC §91): the final dictated text replaces the partial and lands in the note body
    // in one step, same contract the chat composer relies on (DictationSession.insert).
    @Test fun finalTextIsMergedIntoTheNoteBodyLikeTheComposerField() {
        val s = NoteTextState("Shopping\nmilk") {}
        val said = "and eggs"
        s.insertLines(listOf(DictationSession.insert("", said)))
        assertTrue(s.content.contains("and eggs"))
    }
}
