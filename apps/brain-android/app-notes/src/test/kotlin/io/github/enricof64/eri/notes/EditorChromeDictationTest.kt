package io.github.enricof64.eri.notes

import io.github.enricof64.eri.notes.ui.NoteTextState
import io.github.enricof64.eri.notes.ui.editorChromeForDictation
import io.github.enricof64.eri.shared.assist.voice.DictationPhase
import io.github.enricof64.eri.shared.assist.voice.DictationSession
import io.github.enricof64.eri.shared.assist.voice.DictationState
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/**
 * Ticket #44: [editorChromeForDictation] is what decides `View.keepScreenOn`
 * (via [io.github.enricof64.eri.notes.ui.EditorChrome.recording]) and what the
 * live partial shown to the user is. Pure, so it is tested without Compose or
 * a real microphone.
 */
class EditorChromeDictationTest {
    @Test fun recordingKeepsTheScreenOnAndShowsThePartial() {
        val chrome = editorChromeForDictation(
            DictationState(phase = DictationPhase.RECORDING, partial = "stavo dicendo"),
            uploading = false,
            eriEnabled = true,
        )
        // this is exactly what the editor passes to View.keepScreenOn
        assertTrue(chrome.recording, "the screen must stay on while recording")
        assertFalse(chrome.transcribing)
        assertEquals("stavo dicendo", chrome.partial)
    }

    @Test fun idleAndTranscribingDoNotKeepTheScreenOn() {
        assertFalse(editorChromeForDictation(DictationState(phase = DictationPhase.IDLE), false, true).recording)
        val transcribing = editorChromeForDictation(DictationState(phase = DictationPhase.TRANSCRIBING), false, true)
        assertFalse(transcribing.recording)
        assertTrue(transcribing.transcribing)
    }

    @Test fun uploadingAndEriFlagsPassThroughUnchanged() {
        val chrome = editorChromeForDictation(DictationState(), uploading = true, eriEnabled = false)
        assertTrue(chrome.uploading)
        assertFalse(chrome.eriEnabled)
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
