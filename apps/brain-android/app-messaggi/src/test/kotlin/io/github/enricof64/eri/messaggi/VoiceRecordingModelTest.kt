// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi

import io.github.enricof64.eri.messaggi.data.ActiveTimeAccumulator
import io.github.enricof64.eri.messaggi.ui.DISCARD_CONFIRM_THRESHOLD_MILLIS
import io.github.enricof64.eri.messaggi.ui.LevelHistory
import io.github.enricof64.eri.messaggi.ui.VoiceNoteStaging
import io.github.enricof64.eri.messaggi.ui.needsDiscardConfirmation
import java.io.File
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue
import kotlinx.coroutines.test.runTest

/** SPEC 430: the Android-free parts of the WhatsApp-style recorder (discard policy, level history, pause/resume time,
 * discard/send of the staged file). The `MediaRecorder` wiring itself needs a device, see [VoiceRecorderTest]. */
class VoiceRecordingModelTest {
    @Test fun shortRecordingsDiscardAtOnceLongOnesAsk() {
        assertFalse(needsDiscardConfirmation(0))
        assertFalse(needsDiscardConfirmation(DISCARD_CONFIRM_THRESHOLD_MILLIS - 1))
        assertTrue(needsDiscardConfirmation(DISCARD_CONFIRM_THRESHOLD_MILLIS))
        assertTrue(needsDiscardConfirmation(60_000))
    }

    @Test fun levelHistoryKeepsTheNewestAndPadsTheFront() {
        val h = LevelHistory(4)
        assertEquals(listOf(0.05f, 0.05f, 0.05f, 0.05f), h.snapshot().toList())
        h.add(0.5f); h.add(1.5f)
        assertEquals(listOf(0.05f, 0.05f, 0.5f, 1f), h.snapshot().toList())
        h.add(0.1f); h.add(0.2f); h.add(0.3f)
        assertEquals(4, h.size)
        assertEquals(listOf(1f, 0.1f, 0.2f, 0.3f), h.snapshot().toList())
    }

    @Test fun levelHistoryClearStartsOver() {
        val h = LevelHistory(3)
        h.add(0.9f)
        h.clear()
        assertEquals(0, h.size)
        assertEquals(listOf(0.05f, 0.05f, 0.05f), h.snapshot().toList())
    }

    @Test fun resetForgetsEverythingSoDiscardLeavesNoStaleTime() {
        var now = 0L
        val clock = ActiveTimeAccumulator { now }
        clock.start(); now = 4_000L
        clock.pause()
        assertEquals(4_000L, clock.elapsedMillis())
        clock.reset()
        assertEquals(0L, clock.elapsedMillis())
        assertFalse(clock.isRunning)
    }

    @Test fun pauseThenResumeCountsOnlyActiveTime() {
        var now = 0L
        val clock = ActiveTimeAccumulator { now }
        clock.start(); now = 2_000L
        clock.pause(); now = 9_000L
        clock.resume(); now = 10_000L
        assertEquals(3_000L, clock.elapsedMillis())
    }

    @Test fun discardingTheStagedNoteDeletesTheFileAndClearsState() {
        val f = File.createTempFile("voice-discard", ".ogg").apply { writeText("x") }
        val staging = VoiceNoteStaging()
        staging.stage(f, 3_000)
        staging.discard()
        assertFalse(f.exists())
        assertNull(staging.staged.value)
    }

    @Test fun sendingTheStagedNoteUploadsThenDeletesTheFile() = runTest {
        val f = File.createTempFile("voice-send", ".ogg").apply { writeText("x") }
        val staging = VoiceNoteStaging()
        staging.stage(f, 3_000)
        var uploaded: File? = null
        staging.send { uploaded = it.file }
        assertEquals(f, uploaded)
        assertFalse(f.exists())
        assertNull(staging.staged.value)
    }
}
