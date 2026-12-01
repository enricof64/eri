// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi

import io.github.enricof64.eri.messaggi.data.SegmentRecorder
import io.github.enricof64.eri.messaggi.data.VoiceCapturePhase
import io.github.enricof64.eri.messaggi.data.VoiceCaptureSession
import io.github.enricof64.eri.messaggi.data.VoiceDraftStore
import io.github.enricof64.eri.messaggi.data.keepScreenOnFor
import io.github.enricof64.eri.messaggi.ui.StagedVoiceNote
import java.io.File
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** SPEC 496: recording -> interrupted -> resumed -> sent/discarded, and the on-disk draft. The real
 * recorder, service, audio focus and screen flag need a device; everything decidable without one is here. */
class VoiceCaptureSessionTest {
    private val dir: File = kotlin.io.path.createTempDirectory("voice-capture-test").toFile()
    private val store = VoiceDraftStore(dir)
    private var counter = 0
    private var failStart = false
    private var failResume = false
    private var recorders = mutableListOf<FakeRecorder>()
    private var onStopped: () -> Unit = {}
    private var failJoin = false
    private var failSalvage = false

    /** A segment: a real file of [text], `segmentMillis` long. */
    inner class FakeRecorder(val text: String, val segmentMillis: Long) : SegmentRecorder {
        val file = File(dir, "seg-${counter++}.ogg")
        var started = false
        var paused = false
        var cancelled = false
        override fun start(): Boolean { if (failStart) return false; started = true; file.writeText(text); return true }
        override fun pause(): Boolean { paused = true; return true }
        override fun resume(): Boolean { if (failResume) return false; paused = false; return true }
        override fun elapsedActiveMillis() = segmentMillis
        override fun currentFile() = if (started) file else null
        override fun currentAmplitude() = 7
        override fun stopAndFinish(): Pair<File, Long>? =
            if (segmentMillis < 400) { file.delete(); null } else file to segmentMillis
        override fun cancel(): Boolean { cancelled = true; file.delete(); return true }
    }

    private var nextText = "A"
    private var nextMillis = 3_000L
    private fun session() = VoiceCaptureSession(
        newRecorder = { cb -> onStopped = cb; FakeRecorder(nextText, nextMillis).also { recorders += it } },
        store = store,
        join = { a, b ->
            if (failJoin) error("join failed")
            File(dir, "joined-${counter++}.ogg").also { it.writeText(a.readText() + b.readText()) }
        },
        salvage = { f -> if (failSalvage) error("nothing usable") else f.appendText("+salvaged") },
    )

    @Test fun startRecordingThenFinishStagesAnUnflaggedDraftAndPersistsIt() {
        val s = session()
        assertTrue(s.start("!r:x"))
        assertEquals(VoiceCapturePhase.RECORDING, s.state.value.phase)
        assertEquals("!r:x", s.state.value.roomId)
        val note = assertNotNull(s.finish())
        assertFalse(note.interrupted)
        assertEquals(3_000L, note.durationMillis)
        assertEquals(VoiceCapturePhase.IDLE, s.state.value.phase)
        assertEquals(note, store.load("!r:x"))
    }

    @Test fun userPauseAndResumeKeepTheSameSegment() {
        val s = session()
        s.start("r")
        assertTrue(s.pause())
        assertEquals(VoiceCapturePhase.PAUSED, s.state.value.phase)
        assertFalse(s.pause())
        assertTrue(s.resume())
        assertEquals(VoiceCapturePhase.RECORDING, s.state.value.phase)
        assertEquals(1, recorders.size)
    }

    @Test fun anInterruptionNeverThrowsTheAudioAwayAndFlagsTheDraft() {
        val s = session()
        s.start("r")
        val note = assertNotNull(s.interrupt())
        assertTrue(note.interrupted)
        assertTrue(note.file.isFile)
        assertEquals("A", note.file.readText())
        assertFalse(recorders[0].cancelled)
        assertEquals(VoiceCapturePhase.IDLE, s.state.value.phase)
        assertEquals(note, s.pendingDraft("r"))
    }

    @Test fun interruptionWhilePausedByTheUserAlsoKeepsTheAudio() {
        val s = session()
        s.start("r"); s.pause()
        assertNotNull(s.interrupt())
    }

    @Test fun recorderStoppingByItselfIsAnInterruptionNotALoss() {
        val s = session()
        s.start("r")
        onStopped() // MediaRecorder onError / max-duration
        assertEquals(VoiceCapturePhase.IDLE, s.state.value.phase)
        assertTrue(assertNotNull(s.pendingDraft("r")).interrupted)
    }

    @Test fun resumeAfterInterruptionJoinsTheNewSegmentToTheOldOne() {
        val s = session()
        s.start("r")
        val first = assertNotNull(s.interrupt())
        nextText = "B"; nextMillis = 2_000L
        assertTrue(s.start("r", base = first))
        assertNull(s.pendingDraft("r")) // the base is part of the running recording now
        assertEquals(5_000L, s.elapsedMillis())
        val joined = assertNotNull(s.finish())
        assertEquals("AB", joined.file.readText())
        assertEquals(5_000L, joined.durationMillis)
        assertFalse(joined.interrupted)
        assertFalse(first.file.exists()) // the pieces are gone only after the join worked
    }

    @Test fun aSecondInterruptionKeepsAccumulating() {
        val s = session()
        s.start("r")
        var note = assertNotNull(s.interrupt())
        repeat(2) { n ->
            nextText = "x$n"
            s.start("r", note)
            note = assertNotNull(s.interrupt())
        }
        assertEquals("Ax0x1", note.file.readText())
        assertEquals(9_000L, note.durationMillis)
    }

    @Test fun aTooShortResumedSegmentKeepsTheBaseUntouched() {
        val s = session()
        s.start("r")
        val first = assertNotNull(s.interrupt())
        nextMillis = 100L
        s.start("r", first)
        val kept = assertNotNull(s.finish())
        assertEquals(first.file, kept.file)
        assertEquals(3_000L, kept.durationMillis)
    }

    @Test fun aFailedJoinKeepsBothFilesAndNeverDeletesAudio() {
        val s = session()
        s.start("r")
        val first = assertNotNull(s.interrupt())
        failJoin = true; nextText = "B"
        s.start("r", first)
        val kept = assertNotNull(s.finish())
        assertEquals("B", kept.file.readText())
        assertTrue(first.file.isFile)
    }

    @Test fun aTapTooShortWithNothingBeforeIsNotADraft() {
        nextMillis = 100L
        val s = session()
        s.start("r")
        assertNull(s.finish())
        assertNull(store.load("r"))
        assertEquals(VoiceCapturePhase.IDLE, s.state.value.phase)
    }

    @Test fun resumeRefusedByTheRecorderTurnsIntoAKeptInterruptedDraft() {
        val s = session()
        s.start("r"); s.pause()
        failResume = true
        assertFalse(s.resume())
        assertEquals(VoiceCapturePhase.IDLE, s.state.value.phase)
        assertTrue(assertNotNull(s.pendingDraft("r")).interrupted)
    }

    @Test fun micBusyMeansNothingStarted() {
        failStart = true
        val s = session()
        assertFalse(s.start("r"))
        assertEquals(VoiceCapturePhase.IDLE, s.state.value.phase)
    }

    @Test fun discardIsTheOnlyPathThatDeletesAudio() {
        val s = session()
        s.start("r")
        val first = assertNotNull(s.interrupt())
        s.start("r", first)
        s.discard()
        assertFalse(first.file.exists())
        assertNull(store.load("r"))
        assertEquals(VoiceCapturePhase.IDLE, s.state.value.phase)
    }

    @Test fun draftVersionBumpsWhenADraftAppearsOrGoes() {
        val s = session()
        val v0 = s.draftVersion.value
        s.start("r"); s.finish()
        val v1 = s.draftVersion.value
        assertTrue(v1 > v0)
        s.draftConsumed("r")
        assertTrue(s.draftVersion.value > v1)
        assertNull(s.pendingDraft("r"))
    }

    @Test fun aKilledProcessIsRecoveredFromTheLastCheckpoint() {
        val s1 = session()
        s1.start("r")
        s1.checkpoint() // what the controller does every few seconds
        // process dies: a brand-new session, same disk
        val s2 = session()
        assertNull(s2.pendingDraft("r")) // no pending draft yet, only a live checkpoint
        val note = assertNotNull(s2.recover("r"))
        assertTrue(note.interrupted)
        assertEquals("A+salvaged", note.file.readText())
        assertEquals(note, s2.pendingDraft("r"))
        assertNull(s2.recover("r")) // nothing left to recover
    }

    @Test fun recoveryJoinsTheHalfWrittenSegmentToTheEarlierDraft() {
        val s1 = session()
        s1.start("r")
        val base = assertNotNull(s1.interrupt())
        nextText = "B"; nextMillis = 2_000L
        s1.start("r", base)
        s1.checkpoint()
        val s2 = session()
        val note = assertNotNull(s2.recover("r"))
        assertEquals("AB+salvaged", note.file.readText())
        assertEquals(5_000L, note.durationMillis)
    }

    @Test fun anUnsalvageableLiveSegmentStillLeavesTheEarlierDraft() {
        val s1 = session()
        s1.start("r")
        val base = assertNotNull(s1.interrupt())
        s1.start("r", base)
        s1.checkpoint()
        failSalvage = true
        val note = assertNotNull(session().recover("r"))
        assertEquals(base.file, note.file)
    }

    @Test fun recoveryDoesNotTouchARecordingThatIsRunningNow() {
        val s = session()
        s.start("r")
        s.checkpoint()
        assertNull(s.recover("r"))
        assertEquals(VoiceCapturePhase.RECORDING, s.state.value.phase)
    }

    @Test fun draftsOfDifferentRoomsDoNotMix() {
        val s = session()
        s.start("!a:x"); s.finish()
        assertNotNull(s.pendingDraft("!a:x"))
        assertNull(s.pendingDraft("!b:x"))
    }

    @Test fun storeIgnoresADraftWhoseFileIsGone() {
        val f = File(dir, "gone.ogg").also { it.writeText("x") }
        store.save("r", StagedVoiceNote(f, 1_000L, true))
        f.delete()
        assertNull(store.load("r"))
    }

    @Test fun screenStaysOnWhileCapturingOrWhileADraftAwaitsADecision() {
        assertFalse(keepScreenOnFor(capturingHere = false, hasStagedNote = false))
        assertTrue(keepScreenOnFor(capturingHere = true, hasStagedNote = false))
        assertTrue(keepScreenOnFor(capturingHere = false, hasStagedNote = true))
    }
}
