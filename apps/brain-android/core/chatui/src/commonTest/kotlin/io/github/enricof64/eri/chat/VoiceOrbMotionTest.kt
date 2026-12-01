// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.voice.voiceOrbMode
import io.github.enricof64.eri.shared.assist.voice.VoicePhase
import io.github.enricof64.eri.ui.components.ContextLevel
import io.github.enricof64.eri.ui.components.ContextRingMath
import io.github.enricof64.eri.ui.components.OrbMode
import io.github.enricof64.eri.ui.components.VoiceOrbMotion
import kotlin.math.abs
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/** The voice orb's state machine and motion model, and the shared ring's thresholds. */
class VoiceOrbMotionTest {

    @Test fun phasesMapOntoOrbModes() {
        assertEquals(OrbMode.LISTENING, voiceOrbMode(VoicePhase.LISTENING))
        assertEquals(OrbMode.LISTENING, voiceOrbMode(VoicePhase.HEARING))
        assertEquals(OrbMode.THINKING, voiceOrbMode(VoicePhase.THINKING))
        assertEquals(OrbMode.THINKING, voiceOrbMode(VoicePhase.CONNECTING))
        assertEquals(OrbMode.THINKING, voiceOrbMode(VoicePhase.CONFIRMING))
        assertEquals(OrbMode.SPEAKING, voiceOrbMode(VoicePhase.SPEAKING))
        assertEquals(OrbMode.ERROR, voiceOrbMode(VoicePhase.ERROR))
        assertEquals(OrbMode.IDLE, voiceOrbMode(VoicePhase.IDLE))
        // a muted mic does not pretend to listen; ERI's own turn still shows
        assertEquals(OrbMode.IDLE, voiceOrbMode(VoicePhase.LISTENING, muted = true))
        assertEquals(OrbMode.SPEAKING, voiceOrbMode(VoicePhase.SPEAKING, muted = true))
    }

    @Test fun theLevelFollowsTheRightSource() {
        assertEquals(0.7f, VoiceOrbMotion.drive(OrbMode.LISTENING, 0.7f, 0.2f))
        assertEquals(0.2f, VoiceOrbMotion.drive(OrbMode.SPEAKING, 0.7f, 0.2f))
        assertEquals(0f, VoiceOrbMotion.drive(OrbMode.THINKING, 0.7f, 0.2f))
        assertEquals(0f, VoiceOrbMotion.drive(OrbMode.IDLE, 0.7f, 0.2f))
    }

    @Test fun levelRisesFastFallsSlowAndStaysInRange() {
        val dt = 1f / 60f
        val up = VoiceOrbMotion.follow(0f, 1f, dt)
        val down = 1f - VoiceOrbMotion.follow(1f, 0f, dt)
        assertTrue(up > down * 2, "attack ($up) should be much quicker than release ($down)")
        var l = 0f
        repeat(30) { l = VoiceOrbMotion.follow(l, 1f, dt) }
        assertTrue(l > 0.95f, "half a second of voice reaches the top: $l")
        assertEquals(1f, VoiceOrbMotion.follow(1f, 5f, dt))
        assertEquals(0f, VoiceOrbMotion.follow(0f, -3f, dt))
        assertEquals(0f, VoiceOrbMotion.follow(0f, Float.NaN, dt))
        // no time, no change (first frame)
        assertEquals(0.4f, VoiceOrbMotion.follow(0.4f, 1f, 0f))
    }

    @Test fun smoothingDoesNotDependOnTheFrameRate() {
        var at60 = 0f
        repeat(60) { at60 = VoiceOrbMotion.follow(at60, 1f, 1f / 60f) }
        var at120 = 0f
        repeat(120) { at120 = VoiceOrbMotion.follow(at120, 1f, 1f / 120f) }
        assertTrue(abs(at60 - at120) < 1e-3f, "$at60 vs $at120")
    }

    @Test fun looksGlideBetweenModes() {
        val a = VoiceOrbMotion.look(OrbMode.LISTENING)
        val b = VoiceOrbMotion.look(OrbMode.THINKING)
        assertEquals(a, VoiceOrbMotion.mix(a, b, 0f))
        assertEquals(b, VoiceOrbMotion.mix(a, b, 1f))
        val half = VoiceOrbMotion.mix(a, b, 0.5f)
        assertEquals((a.think + b.think) / 2, half.think)
        assertEquals(b, VoiceOrbMotion.mix(a, b, 3f))
        // each mode has its own character
        assertEquals(1f, VoiceOrbMotion.look(OrbMode.THINKING).think)
        assertEquals(0f, VoiceOrbMotion.look(OrbMode.LISTENING).think)
        assertEquals(1f, VoiceOrbMotion.look(OrbMode.ERROR).error)
        assertTrue(VoiceOrbMotion.look(OrbMode.LISTENING).wobble > VoiceOrbMotion.look(OrbMode.IDLE).wobble)
        // ~90 % of a transition in about a third of a second
        var k = 0f
        repeat(21) { k += (1f - k) * VoiceOrbMotion.step(1f / 60f, VoiceOrbMotion.MODE_RATE) }
        assertTrue(k in 0.85f..0.95f, "glide after 350 ms: $k")
    }

    @Test fun hapticTickOnlyWhenErisTurnChanges() {
        val gap = VoiceOrbMotion.MIN_TICK_GAP_MS
        assertFalse(VoiceOrbMotion.shouldTick(null, OrbMode.LISTENING, 10_000), "not on the first show")
        assertTrue(VoiceOrbMotion.shouldTick(OrbMode.IDLE, OrbMode.LISTENING, 10_000))
        assertTrue(VoiceOrbMotion.shouldTick(OrbMode.LISTENING, OrbMode.THINKING, 10_000))
        assertTrue(VoiceOrbMotion.shouldTick(OrbMode.THINKING, OrbMode.SPEAKING, 10_000))
        assertFalse(VoiceOrbMotion.shouldTick(OrbMode.SPEAKING, OrbMode.IDLE, 10_000), "not into idle")
        assertFalse(VoiceOrbMotion.shouldTick(OrbMode.THINKING, OrbMode.ERROR, 10_000), "not into error")
        assertFalse(VoiceOrbMotion.shouldTick(OrbMode.LISTENING, OrbMode.LISTENING, 10_000), "no change, no tick")
        assertFalse(VoiceOrbMotion.shouldTick(OrbMode.LISTENING, OrbMode.THINKING, gap - 1), "not a buzz storm")
        assertTrue(VoiceOrbMotion.shouldTick(OrbMode.LISTENING, OrbMode.THINKING, gap))
    }

    @Test fun redrawsAreThrottledWhenNothingHappensOrOnBatterySaver() {
        assertEquals(0L, VoiceOrbMotion.frameIntervalNanos(OrbMode.LISTENING, powerSave = false))
        assertEquals(0L, VoiceOrbMotion.frameIntervalNanos(OrbMode.SPEAKING, powerSave = false))
        assertEquals(VoiceOrbMotion.IDLE_FRAME_NS, VoiceOrbMotion.frameIntervalNanos(OrbMode.IDLE, powerSave = false))
        assertEquals(VoiceOrbMotion.SAVER_FRAME_NS, VoiceOrbMotion.frameIntervalNanos(OrbMode.LISTENING, powerSave = true))
        assertTrue(VoiceOrbMotion.outlinePoints(true) < VoiceOrbMotion.outlinePoints(false))
    }

    @Test fun outlineAndWaveStayBounded() {
        for (i in 0..200) {
            val th = i / 200f * 6.2832f
            val r = VoiceOrbMotion.outline(th, i * 0.37f, 0.2f)
            assertTrue(r in 0.79f..1.21f, "outline $r")
            assertEquals(1f, VoiceOrbMotion.outline(th, i * 0.37f, 0f))
            val w = VoiceOrbMotion.wave(i / 200f, i * 0.11f, i % 3)
            assertTrue(w in -1f..1f, "wave $w")
        }
        // the ribbons meet the edges at zero
        assertTrue(abs(VoiceOrbMotion.wave(0f, 1.3f, 0)) < 1e-6f)
        assertTrue(abs(VoiceOrbMotion.wave(1f, 1.3f, 2)) < 1e-6f)
    }

    // ── the shared context ring: same rules as the web (context-ring.js) ──────

    @Test fun ringTurnsRedAtTheEngineThresholdOrAt80() {
        assertEquals(80.0, ContextRingMath.highFrom(null))
        assertEquals(75.0, ContextRingMath.highFrom(75.0))
        assertEquals(80.0, ContextRingMath.highFrom(0.0))
        assertEquals(80.0, ContextRingMath.highFrom(140.0))
        assertEquals(80.0, ContextRingMath.highFrom(Double.NaN))
        assertEquals(ContextLevel.LOW, ContextRingMath.level(49.9, 75.0))
        assertEquals(ContextLevel.MID, ContextRingMath.level(50.0, 75.0))
        assertEquals(ContextLevel.MID, ContextRingMath.level(74.9, 75.0))
        assertEquals(ContextLevel.HIGH, ContextRingMath.level(75.0, 75.0))
        assertEquals(ContextLevel.MID, ContextRingMath.level(79.0))
        assertEquals(ContextLevel.HIGH, ContextRingMath.level(80.0))
        // ERI Code: Pi's threshold in tokens
        assertEquals(90.0, ContextRingMath.thresholdPercent(180_000, 200_000))
        assertEquals(null, ContextRingMath.thresholdPercent(null, 200_000))
        assertEquals(null, ContextRingMath.thresholdPercent(1000, 0))
        val codeHigh = ContextRingMath.highFrom(ContextRingMath.thresholdPercent(180_000, 200_000))
        assertEquals(ContextLevel.MID, ContextRingMath.level(85.0, codeHigh))
        assertEquals(ContextLevel.HIGH, ContextRingMath.level(90.0, codeHigh))
    }
}
