// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.assist.voice.speaker.SpeakerCentroid
import io.github.enricof64.eri.shared.assist.voice.speaker.SpeakerGate
import io.github.enricof64.eri.shared.assist.voice.speaker.SpeakerGateConfig
import io.github.enricof64.eri.shared.assist.voice.speaker.SpeakerProfile
import io.github.enricof64.eri.shared.assist.voice.speaker.SpeakerVerdict
import io.github.enricof64.eri.shared.assist.voice.speaker.SpeakerVerifier
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/** The owner = loud frames (embedding [1,0,0]); somebody else = medium frames ([0,1,0]); quiet = no embedding. */
internal class FakeVerifier(override val ready: Boolean = true) : SpeakerVerifier {
    override val modelId = "fake"
    var calls = 0
    override fun embed(pcm: ShortArray): FloatArray? {
        calls++
        val peak = pcm.maxOf { kotlin.math.abs(it.toInt()) }
        return when {
            peak > 6000 -> floatArrayOf(1f, 0f, 0f)
            peak > 1000 -> floatArrayOf(0f, 1f, 0f)
            else -> null
        }
    }
}

private val OWNER = ShortArray(512) { if (it % 2 == 0) 8000 else -8000 }
private val OTHER = ShortArray(512) { if (it % 2 == 0) 3000 else -3000 }
private val QUIET = ShortArray(512)

internal val GATE_PROFILE = SpeakerProfile("u1", "fake", 1L, listOf(SpeakerCentroid("it", "normal", listOf(1f, 0f, 0f), 1L)))

private fun gate(v: SpeakerVerifier = FakeVerifier(), cfg: SpeakerGateConfig = SpeakerGateConfig(), run: (() -> Unit) -> Unit = { it() }) =
    SpeakerGate(cfg, GATE_PROFILE, v, run)

private fun SpeakerGate.feed(frame: ShortArray, n: Int, speech: Boolean = true) = repeat(n) { onFrame(frame, speech) }

class SpeakerGateTest {

    @Test fun noVerdictUntilEnoughVoice() {
        val g = gate()
        g.feed(OWNER, 5)
        assertEquals(SpeakerVerdict.UNKNOWN, g.verdict())
        g.feed(OWNER, 20)
        assertEquals(SpeakerVerdict.USER, g.verdict())
    }

    @Test fun anotherVoiceIsRecognisedAsOther() {
        val g = gate()
        g.feed(OTHER, 30)
        assertEquals(SpeakerVerdict.OTHER, g.verdict())
    }

    @Test fun aStaleScoreIsUnknown() {
        val g = gate()
        g.feed(OWNER, 30)
        assertEquals(SpeakerVerdict.USER, g.verdict())
        g.feed(QUIET, 25, speech = false)                  // 800 ms later nothing new has been scored
        assertEquals(SpeakerVerdict.UNKNOWN, g.verdict())
    }

    @Test fun theAudioPathNeverWaitsForTheVerifier() {
        val jobs = mutableListOf<() -> Unit>()
        val v = FakeVerifier()
        val g = gate(v) { jobs += it }                       // a worker that is busy: nothing runs yet
        g.feed(OWNER, 40)
        assertEquals(0, v.calls)
        assertEquals(SpeakerVerdict.UNKNOWN, g.verdict())    // no score yet = today's behaviour
        jobs.last()()                                        // the worker catches up
        assertEquals(1, v.calls)
        assertEquals(SpeakerVerdict.USER, g.verdict())
    }

    @Test fun aVerifierThatIsNotReadyStaysOutOfTheWay() {
        val v = FakeVerifier(ready = false)
        val g = gate(v)
        g.feed(OWNER, 60)
        assertEquals(0, v.calls)
        assertEquals(SpeakerVerdict.UNKNOWN, g.verdict())
        assertTrue(g.frameIsUser(speech = true, nearUser = true))
        assertFalse(g.frameIsUser(speech = true, nearUser = false))
        assertTrue(g.allowsBargeIn())
    }

    @Test fun endOfTurnCountsOnlyTheOwnersFrames() {
        val g = gate()
        g.feed(OWNER, 30)
        assertTrue(g.frameIsUser(speech = true, nearUser = false), "the owner speaking softly still counts")
        assertFalse(g.frameIsUser(speech = false, nearUser = true))
        val h = gate()
        h.feed(OTHER, 30)
        assertFalse(h.frameIsUser(speech = true, nearUser = true), "other people's voice near the phone is silence")
    }

    @Test fun oneBadWindowDoesNotFlipTheVerdict() {
        val g = gate()
        g.feed(OWNER, 30)
        g.feed(OTHER, 36)                                    // the first window made only of someone else is smoothed with the owner's (0.5)
        assertEquals(SpeakerVerdict.USER, g.verdict())
        g.feed(OTHER, 6)                                     // the second one is not (0.25)
        assertEquals(SpeakerVerdict.OTHER, g.verdict())
    }

    @Test fun aTurnOfOnlyOtherVoicesIsNotAccepted() {
        val g = gate()
        g.feed(OTHER, 30)
        g.beginTurn()
        repeat(12) { g.frameIsUser(true, true) }
        assertFalse(g.turnAccepted())
        g.beginTurn()
        assertTrue(g.turnAccepted())
        val h = gate()
        h.feed(OWNER, 30)
        h.beginTurn()
        repeat(12) { h.frameIsUser(true, true) }
        assertTrue(h.turnAccepted())
    }

    @Test fun anUnsureTurnIsAcceptedAsBefore() {
        val g = gate(FakeVerifier(), SpeakerGateConfig(acceptAt = 2f, rejectAt = -2f))   // never sure
        g.feed(OTHER, 30)
        g.beginTurn()
        repeat(40) { assertTrue(g.frameIsUser(true, true)) }
        assertTrue(g.turnAccepted())
        assertTrue(g.allowsBargeIn())
    }

    @Test fun bargeInIsBlockedOnlyForOtherVoices() {
        val g = gate()
        g.feed(OTHER, 30)
        assertFalse(g.allowsBargeIn())
        val h = gate()
        h.feed(OWNER, 30)
        assertTrue(h.allowsBargeIn())
    }

    @Test fun eachUseCanBeSwitchedOff() {
        val g = gate(FakeVerifier(), SpeakerGateConfig(useForClose = false, useForBarge = false, useForDiscard = false))
        g.feed(OTHER, 30)
        assertTrue(g.frameIsUser(true, true))
        assertTrue(g.allowsBargeIn())
        g.beginTurn()
        repeat(20) { g.frameIsUser(true, true) }
        assertTrue(g.turnAccepted())
    }

    @Test fun statsCountWindowsAndTime() {
        val g = gate()
        g.feed(OWNER, 60)
        assertTrue(g.stats.windows >= 3)
        assertTrue(g.stats.maxMicros >= 0)
        assertTrue(g.logLine().startsWith("voce:"))
    }
}

class SpeakerGateTurnVerdictTest {
    @Test fun turnVerdictFollowsTheCountedFrames() {
        val g = gate()
        assertEquals(SpeakerVerdict.UNKNOWN, g.turnVerdict())
        g.feed(OWNER, 20)
        g.frameIsUser(true, true)
        assertEquals(SpeakerVerdict.USER, g.turnVerdict())
        g.beginTurn()
        assertEquals(SpeakerVerdict.UNKNOWN, g.turnVerdict())
        g.reset()
        g.feed(OTHER, 20)
        repeat(12) { g.frameIsUser(true, true) }
        assertEquals(SpeakerVerdict.OTHER, g.turnVerdict())
    }
}
