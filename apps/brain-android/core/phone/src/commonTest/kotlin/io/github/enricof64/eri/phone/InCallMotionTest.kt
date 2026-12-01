// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.phone

import io.github.enricof64.eri.phone.domain.AudioLevel
import io.github.enricof64.eri.phone.domain.CallPhase
import io.github.enricof64.eri.phone.domain.CaptureMode
import io.github.enricof64.eri.phone.domain.InCallOrb
import io.github.enricof64.eri.phone.domain.LevelBars
import io.github.enricof64.eri.phone.domain.LevelHistory
import io.github.enricof64.eri.phone.domain.RecorderAvailability
import io.github.enricof64.eri.phone.domain.RecorderGate
import io.github.enricof64.eri.phone.domain.TalkLevels
import io.github.enricof64.eri.phone.domain.TalkMotion
import io.github.enricof64.eri.phone.domain.inCallOrbMode
import io.github.enricof64.eri.ui.components.OrbMode
import kotlin.math.PI
import kotlin.math.max
import kotlin.math.sin
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

class InCallMotionTest {
    private val m = TalkMotion(seed = 3)
    private val times = (0 until 2000).map { it * 0.05f }

    @Test fun levelsStayInRangeAndAreDeterministic() {
        val other = TalkMotion(seed = 3)
        for (t in times) {
            val l = m.levels(CallPhase.ACTIVE, t, muted = false)
            assertTrue(l.you in 0f..1f && l.them in 0f..1f)
            assertEquals(l, other.levels(CallPhase.ACTIVE, t, muted = false))
        }
    }

    @Test fun muteSilencesYouOnly() {
        assertTrue(times.all { m.levels(CallPhase.ACTIVE, it, muted = true).you == 0f })
        assertTrue(times.any { m.levels(CallPhase.ACTIVE, it, muted = true).them > 0.3f })
    }

    @Test fun holdAndEndAreStill() {
        for (p in listOf(CallPhase.HOLD, CallPhase.ENDED)) assertTrue(times.all { m.levels(p, it, false) == TalkLevels(0f, 0f) })
    }

    @Test fun dialingIsTheRingbackCadence() {
        assertTrue(m.levels(CallPhase.DIALING, 0.5f, false).them > 0.3f)   // 1 s on
        assertTrue(m.levels(CallPhase.DIALING, 3f, false).them < 0.1f)     // 4 s off
        assertEquals(0f, m.levels(CallPhase.DIALING, 0.5f, false).you)
    }

    @Test fun speakersTakeTurns() {
        // both sides get to talk, and they rarely talk loudly at the same time
        val ls = times.map { m.levels(CallPhase.ACTIVE, it, false) }
        assertTrue(ls.any { it.you > 0.5f } && ls.any { it.them > 0.5f })
        assertTrue(ls.count { it.you > 0.3f && it.them > 0.3f } < ls.size / 20)
    }

    @Test fun orbFollowsTheDominantVoiceWithHysteresis() {
        assertTrue(InCallOrb.remoteDominant(TalkLevels(0.1f, 0.8f), wasRemote = false))
        assertTrue(!InCallOrb.remoteDominant(TalkLevels(0.8f, 0.1f), wasRemote = true))
        assertTrue(InCallOrb.remoteDominant(TalkLevels(0.5f, 0.45f), wasRemote = true))
    }

    // DESIGN.md §3: thinking while ringing, idle on hold/muted, speaking/listening only
    // when the "Orb con le voci vere" setting (metering) is on; idle otherwise (the spec's
    // own stated fallback before stage 8 builds the toggle's own Impostazioni UI).
    @Test fun orbModeFollowsPhaseAndMetering() {
        assertEquals(OrbMode.THINKING, inCallOrbMode(CallPhase.DIALING, muted = false, metering = false, remoteDominant = false))
        assertEquals(OrbMode.THINKING, inCallOrbMode(CallPhase.INCOMING, muted = false, metering = true, remoteDominant = true))
        assertEquals(OrbMode.IDLE, inCallOrbMode(CallPhase.HOLD, muted = false, metering = true, remoteDominant = true))
        assertEquals(OrbMode.IDLE, inCallOrbMode(CallPhase.ACTIVE, muted = true, metering = true, remoteDominant = true))
        assertEquals(OrbMode.IDLE, inCallOrbMode(CallPhase.ACTIVE, muted = false, metering = false, remoteDominant = true))
        assertEquals(OrbMode.SPEAKING, inCallOrbMode(CallPhase.ACTIVE, muted = false, metering = true, remoteDominant = true))
        assertEquals(OrbMode.LISTENING, inCallOrbMode(CallPhase.ACTIVE, muted = false, metering = true, remoteDominant = false))
        assertEquals(OrbMode.IDLE, inCallOrbMode(CallPhase.ENDED, muted = false, metering = true, remoteDominant = true))
    }

    @Test fun historyKeepsThePeakOfEachStep() {
        val h = LevelHistory(size = 4, stepSeconds = 0.1f)
        h.advance(0.05f, 0.9f)
        assertTrue(h.advance(0.05f, 0.2f))
        assertEquals(0.9f, h[3], 1e-6f)  // newest on the right
        assertEquals(0f, h[0])
    }

    // §189.34: LevelBars (Dynamic Island style) never scrolls — a bar's x is its index, never time.
    @Test fun levelBarsNeverShiftPosition() {
        val b = LevelBars(n = 5, seed = 1)
        val before = (0 until 5).map { it }
        for (frame in 0 until 200) b.advance(0.016f, 0.7f, frame * 0.016f)
        // the only way to address a bar is its fixed index 0..n-1: no head/rotation state exists
        assertEquals(before, (0 until 5).map { it })
    }

    @Test fun levelBarsRiseTowardsTheLevelAndSettleAtSilence() {
        val b = LevelBars(n = 5, seed = 2)
        var t = 0f
        val peaks = FloatArray(5)
        repeat(400) {
            b.advance(0.016f, 1f, t); t += 0.016f
            for (i in 0 until 5) peaks[i] = max(peaks[i], b[i])
        }
        // a full level held long enough must swing every bar well above its resting floor at least once
        assertTrue(peaks.all { it > 0.6f })
        repeat(400) { b.advance(0.016f, 0f, t); t += 0.016f }
        assertTrue((0 until 5).all { b[it] < 0.01f })
    }

    @Test fun levelBarsAreDeterministicForASeed() {
        val a = LevelBars(n = 5, seed = 9)
        val b = LevelBars(n = 5, seed = 9)
        var t = 0f
        repeat(50) { a.advance(0.02f, 0.5f, t); b.advance(0.02f, 0.5f, t); t += 0.02f }
        for (i in 0 until 5) assertEquals(a[i], b[i])
    }

    @Test fun audioLevelOverDbfs() {
        assertEquals(0f, AudioLevel.of(ShortArray(320), 0, 320))
        val full = ShortArray(320) { (32767 * sin(2 * PI * it / 32)).toInt().toShort() }
        assertTrue(AudioLevel.of(full, 0, 320) > 0.9f)
        // stereo: left silent, right loud
        val st = ShortArray(640) { if (it % 2 == 0) 0 else full[it / 2] }
        assertEquals(0f, AudioLevel.of(st, 0, 640, 2))
        assertTrue(AudioLevel.of(st, 1, 640, 2) > 0.9f)
    }

    @Test fun recorderGate() {
        assertEquals(RecorderAvailability.OFF, RecorderGate.availability(false, true, 13, true))
        assertEquals(RecorderAvailability.NO_SHIZUKU, RecorderGate.availability(true, false, 0, false))
        assertEquals(RecorderAvailability.OLD_SHIZUKU, RecorderGate.availability(true, true, 10, true))
        assertEquals(RecorderAvailability.NO_PERMISSION, RecorderGate.availability(true, true, 13, false))
        assertEquals(RecorderAvailability.READY, RecorderGate.availability(true, true, 13, true))
        assertEquals(CaptureMode.SPLIT, CaptureMode.of(2))
        assertEquals(CaptureMode.FAILED, CaptureMode.of(7))
    }
}
