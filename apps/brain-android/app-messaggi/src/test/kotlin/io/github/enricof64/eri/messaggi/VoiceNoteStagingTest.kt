// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi

import io.github.enricof64.eri.messaggi.ui.StagedVoiceNote
import io.github.enricof64.eri.messaggi.ui.VoiceNoteStaging
import java.io.File
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue
import kotlinx.coroutines.test.runTest

/**
 * [VoiceNoteStaging] (feature request, Part B: "ti dà la possibilità di scegliere se inviarlo,
 * cancellarlo... prima di inviarlo") — the staged-voice-note state machine pulled out of
 * [io.github.enricof64.eri.messaggi.ui.ConversationViewModel] specifically so it is unit-testable
 * at all: that ViewModel cannot be constructed in this module's JVM tests (its field initializers
 * reach into a real [android.content.Context]), and in fact there is NO existing test of
 * [io.github.enricof64.eri.messaggi.ui.ConversationViewModel.stagedAttachment] either, despite
 * that flow's own doc reading as a precedent for this one — only its downstream pure function
 * ([io.github.enricof64.eri.messaggi.ui.canSendComposer], see [ConversationScreenTest]) is
 * tested. These assertions are therefore against [VoiceNoteStaging] directly, not a ViewModel.
 */
class VoiceNoteStagingTest {
    private fun tempFile(): File = File.createTempFile("voice-note-staging-test", ".ogg").apply { writeText("not real audio, just needs to exist") }

    @Test fun nothingStagedInitially() {
        assertNull(VoiceNoteStaging().staged.value)
    }

    @Test fun stagingSetsTheCurrentNote() {
        val staging = VoiceNoteStaging()
        val file = tempFile()
        staging.stage(file, durationMillis = 4_200L)
        assertEquals(StagedVoiceNote(file, 4_200L), staging.staged.value)
    }

    @Test fun discardingDeletesTheFileAndClearsState() {
        val staging = VoiceNoteStaging()
        val file = tempFile()
        staging.stage(file, durationMillis = 1_000L)
        staging.discard()
        assertNull(staging.staged.value)
        assertFalse(file.exists())
    }

    @Test fun discardingWithNothingStagedIsANoOp() {
        val staging = VoiceNoteStaging()
        staging.discard() // must not throw with nothing staged
        assertNull(staging.staged.value)
    }

    @Test fun sendingWithNothingStagedNeverCallsUpload() = runTest {
        val staging = VoiceNoteStaging()
        var called = false
        staging.send { called = true }
        assertFalse(called)
    }

    @Test fun successfulSendClearsStateAndDeletesTheFile() = runTest {
        val staging = VoiceNoteStaging()
        val file = tempFile()
        staging.stage(file, durationMillis = 2_500L)
        var uploaded: StagedVoiceNote? = null
        staging.send { uploaded = it }
        assertEquals(2_500L, uploaded?.durationMillis)
        assertNull(staging.staged.value)
        assertFalse(file.exists())
    }

    @Test fun failedUploadRestoresTheStagedNoteAndKeepsTheFile() = runTest {
        val staging = VoiceNoteStaging()
        val file = tempFile()
        val original = StagedVoiceNote(file, 3_000L)
        staging.stage(file, durationMillis = 3_000L)
        var thrown: Throwable? = null
        try {
            staging.send { throw RuntimeException("upload failed") }
        } catch (e: Exception) {
            thrown = e
        }
        assertTrue(thrown is RuntimeException)
        // Never silently drops the recording — same discipline
        // ConversationViewModel.sendStagedAttachment's own doc documents for the image/video case.
        assertEquals(original, staging.staged.value)
        assertTrue(file.exists())
        file.delete()
    }

    @Test fun stagingANewNoteBeforeSendingReplacesWhateverWasAlreadyStaged() {
        val staging = VoiceNoteStaging()
        val first = tempFile()
        val second = tempFile()
        staging.stage(first, durationMillis = 1_000L)
        staging.stage(second, durationMillis = 2_000L)
        assertEquals(StagedVoiceNote(second, 2_000L), staging.staged.value)
        first.delete()
        second.delete()
    }
}

class VoiceNoteStagingResumeTest {
    private fun tempFile(): File = File.createTempFile("voice-note-resume-test", ".ogg").apply { writeText("x") }

    @Test fun takeForResumeKeepsTheFileAndClearsTheReviewState() {
        val staging = VoiceNoteStaging()
        val note = StagedVoiceNote(tempFile(), 3_000L, interrupted = true)
        staging.stage(note)
        assertEquals(note, staging.takeForResume())
        assertNull(staging.staged.value)
        assertTrue(note.file.exists())
    }

    @Test fun stagingTheSameNoteTwiceIsIdempotent() {
        val staging = VoiceNoteStaging()
        val note = StagedVoiceNote(tempFile(), 1_000L)
        staging.stage(note)
        staging.stage(note)
        assertEquals(note, staging.staged.value)
    }

    @Test fun takeForResumeWithNothingStagedIsNull() {
        assertNull(VoiceNoteStaging().takeForResume())
    }
}
