// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.ui

import io.github.enricof64.eri.ui.components.OrbMode
import io.github.enricof64.eri.ui.components.RingMath
import io.github.enricof64.eri.ui.components.VoiceOrbMotion
import io.github.enricof64.eri.ui.components.VoiceVisuals
import io.github.enricof64.eri.ui.theme.DarkPalette
import io.github.enricof64.eri.ui.theme.LightPalette
import io.github.enricof64.eri.ui.theme.OrbAccent
import io.github.enricof64.eri.ui.theme.ThemeMode
import io.github.enricof64.eri.ui.theme.ThemeSettings
import io.github.enricof64.eri.ui.theme.TimeOfDay
import kotlin.math.abs
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

/** EriOrb v2 (ORB.md): state table, interpolation, smoothing, touch; plus the design tokens' pure parts. */
class EriOrbMotionTest {
    private val dt = 1f / 60f

    @Test fun stateTableMatchesTheSpec() {
        val idle = VoiceOrbMotion.look(OrbMode.IDLE)
        assertEquals(VoiceOrbMotion.Look(0.15f, 0.025f, 14f, 0f, 0f, 0.35f, 0.22f), idle)
        assertEquals(VoiceOrbMotion.Look(1f, 0.035f, 32f, 0f, 0f, 0.7f, 0.35f), VoiceOrbMotion.look(OrbMode.LISTENING))
        assertEquals(VoiceOrbMotion.Look(0.1f, 0.02f, 140f, 1f, 0f, 0.6f, 0.9f), VoiceOrbMotion.look(OrbMode.THINKING))
        assertEquals(VoiceOrbMotion.Look(0.9f, 0.04f, 55f, 0f, 0f, 0.85f, 0.45f), VoiceOrbMotion.look(OrbMode.SPEAKING))
        assertEquals(VoiceOrbMotion.Look(0f, 0.01f, 0f, 0f, 1f, 0.45f, 0f), VoiceOrbMotion.look(OrbMode.ERROR))
        assertEquals(6.5f, VoiceOrbMotion.MODE_RATE)
    }

    @Test fun lookInterpolatesTowardsTheNewStateAtRate6_5() {
        val v = VoiceVisuals(OrbMode.IDLE)
        v.setMode(OrbMode.THINKING)
        v.advance(0.15f, 0f, 0f)
        // 1 - e^(-6.5 × 0.15) ≈ 0.623 of the way after 150 ms
        assertTrue(abs(v.look.think - 0.623f) < 0.01f, "think after 150 ms: ${v.look.think}")
        assertTrue(abs(v.look.spin - (14f + (140f - 14f) * 0.623f)) < 1.5f, "spin ${v.look.spin}")
        repeat(120) { v.advance(dt, 0f, 0f) }
        assertTrue(abs(v.look.think - 1f) < 1e-3f)
        // same result whatever the frame rate
        val a = VoiceVisuals(OrbMode.IDLE).apply { setMode(OrbMode.SPEAKING); repeat(30) { advance(1f / 60f, 0f, 0f) } }
        val b = VoiceVisuals(OrbMode.IDLE).apply { setMode(OrbMode.SPEAKING); repeat(60) { advance(1f / 120f, 0f, 0f) } }
        assertTrue(abs(a.look.wobble - b.look.wobble) < 1e-3f)
    }

    @Test fun levelRisesAt22FallsAt5AndFollowsTheRightSource() {
        val v = VoiceVisuals(OrbMode.LISTENING)
        v.advance(0.1f, 1f, 0f)
        assertTrue(abs(v.currentLevel - (1f - kotlin.math.exp(-2.2f))) < 1e-3f, "attack ${v.currentLevel}")
        val peak = v.currentLevel
        v.advance(0.1f, 0f, 0f)
        assertTrue(abs(v.currentLevel - peak * kotlin.math.exp(-0.5f)) < 1e-3f, "release ${v.currentLevel}")
        // speaking follows ERI's voice, not the mic
        val s = VoiceVisuals(OrbMode.SPEAKING)
        repeat(30) { s.advance(dt, 1f, 0f) }
        assertEquals(0f, s.currentLevel)
        repeat(30) { s.advance(dt, 0f, 0.8f) }
        assertTrue(s.currentLevel > 0.75f)
    }

    @Test fun pressSwellsQuicklyAndReleasesSlowlyAndFeedsTheLevel() {
        val v = VoiceVisuals(OrbMode.IDLE)
        v.pressDown()
        assertEquals(1, v.tapCount)
        v.advance(0.1f, 0f, 0f)
        val pressIn = v.press
        assertTrue(abs(pressIn - (1f - kotlin.math.exp(-1.4f))) < 1e-3f)
        assertTrue(v.currentLevel > 0f, "pressing feeds the level even when idle")
        assertTrue(v.currentLevel <= 0.35f + 1e-4f)
        v.release()
        v.advance(0.1f, 0f, 0f)
        assertTrue(abs(v.press - pressIn * kotlin.math.exp(-0.4f)) < 1e-3f, "slow release ${v.press}")
        // tap ripples live 1.1 s; no more than MAX_TAPS at once
        repeat(10) { v.pressDown() }
        assertEquals(VoiceOrbMotion.MAX_TAPS, v.tapCount)
        v.release()
        repeat(70) { v.advance(dt, 0f, 0f) }
        assertEquals(0, v.tapCount)
        assertTrue(VoiceOrbMotion.frameIntervalNanos(OrbMode.IDLE, powerSave = false, busy = true) == 0L)
    }

    @Test fun pullLeansTowardsTheFingerAndComesBack() {
        val v = VoiceVisuals(OrbMode.IDLE)
        v.pointer(1f, 0f)
        repeat(60) { v.advance(dt, 0f, 0f) }
        assertTrue(v.pullX > 0.99f)
        // the outline leans up to 9 % toward the finger
        val toward = VoiceOrbMotion.outline(0f, 0f, 0f, 1f, 0f)
        val away = VoiceOrbMotion.outline(Math.PI.toFloat(), 0f, 0f, 1f, 0f)
        assertEquals(1.09f, toward, 1e-4f)
        assertEquals(0.91f, away, 1e-4f)
        v.release()
        repeat(120) { v.advance(dt, 0f, 0f) }
        assertTrue(abs(v.pullX) < 0.01f)
    }

    @Test fun radiusEnergyAndHaloFollowTheFormulas() {
        val think = VoiceOrbMotion.look(OrbMode.THINKING)
        // t = 0: no breathing; thinking shrinks by 7 %
        assertEquals(0.93f, VoiceOrbMotion.baseFactor(think, 0f, 0f, 0f), 1e-4f)
        val listen = VoiceOrbMotion.look(OrbMode.LISTENING)
        assertEquals(1f + 0.12f + 0.07f, VoiceOrbMotion.baseFactor(listen, 0f, 1f, 1f), 1e-4f)
        assertEquals(0.035f + 0.17f, VoiceOrbMotion.deform(listen, 1f, 0f), 1e-4f)
        assertEquals(1f, VoiceOrbMotion.energy(VoiceOrbMotion.look(OrbMode.SPEAKING), 1f, 1f))
        assertEquals(0.35f * 0.45f, VoiceOrbMotion.energy(VoiceOrbMotion.look(OrbMode.IDLE), 0f, 0f), 1e-4f)
        assertEquals(0.16f, VoiceOrbMotion.haloAlpha(dark = true, energy = 0f), 1e-4f)
        assertEquals(0.22f + 0.34f, VoiceOrbMotion.haloAlpha(dark = false, energy = 1f), 1e-4f)
        assertEquals(0f, VoiceOrbMotion.rippleStrength(VoiceOrbMotion.look(OrbMode.ERROR), 1f))
    }

    @Test fun timeOfDayAndTokens() {
        assertEquals(TimeOfDay.NOTTE, TimeOfDay.fromHour(3))
        assertEquals(TimeOfDay.MATTINA, TimeOfDay.fromHour(5))
        assertEquals(TimeOfDay.MATTINA, TimeOfDay.fromHour(11))
        assertEquals(TimeOfDay.POMERIGGIO, TimeOfDay.fromHour(12))
        assertEquals(TimeOfDay.SERA, TimeOfDay.fromHour(18))
        assertEquals(TimeOfDay.NOTTE, TimeOfDay.fromHour(22))
        assertEquals(OrbAccent.LILAC, TimeOfDay.NOTTE.bias)
        assertEquals(OrbAccent.AQUA, TimeOfDay.POMERIGGIO.bias)
        assertEquals(DarkPalette.amber to DarkPalette.lilac, TimeOfDay.SERA.colors(DarkPalette))
        assertEquals(LightPalette.lilac to LightPalette.aqua, TimeOfDay.NOTTE.colors(LightPalette))
        assertTrue(DarkPalette.isDark && !LightPalette.isDark)
        assertEquals(ThemeMode.SYSTEM, ThemeSettings.parse(null))
        assertEquals(ThemeMode.LIGHT, ThemeSettings.parse("LIGHT"))
        assertEquals(ThemeMode.SYSTEM, ThemeSettings.parse("sepia"))
    }

    @Test fun ringAndSparklineMath() {
        assertEquals(0f, RingMath.sweep(-1f))
        assertEquals(270f, RingMath.sweep(2f))
        assertEquals(135f, RingMath.sweep(0.5f))
        assertEquals(0f, RingMath.sweep(Float.NaN))
        assertEquals(0f, RingMath.norm(10.0, 0.0, 10.0))
        assertEquals(1f, RingMath.norm(0.0, 0.0, 10.0))
        assertEquals(0.5f, RingMath.norm(3.0, 3.0, 3.0))
    }

    @Test fun onDeviceCueFadesInOverAnyModeAndOut() {
        val v = VoiceVisuals(OrbMode.THINKING)
        assertEquals(0f, v.local)
        v.setOnDevice(true)
        v.advance(0.4f, 0f, 0f)
        // 1 - e^(-2.5 × 0.4) ≈ 0.63 after 400 ms: a soft fade, not a jump
        assertTrue(abs(v.local - 0.632f) < 0.01f, "local after 400 ms: ${v.local}")
        repeat(240) { v.advance(dt, 0f, 0f) }
        assertTrue(v.local > 0.99f)
        // additive: the mode's look is untouched
        assertEquals(VoiceOrbMotion.look(OrbMode.THINKING).think, v.look.think, 1e-3f)
        v.setOnDevice(false)
        repeat(240) { v.advance(dt, 0f, 0f) }
        assertTrue(v.local < 0.01f)
    }

    @Test fun onDeviceCueIsQuietAndCalm() {
        // nothing at all off the phone
        assertEquals(0f, VoiceOrbMotion.localRingAlpha(0f, 1.3f, dark = true))
        assertEquals(1f, VoiceOrbMotion.plasmaSpeed(0f))
        assertEquals(0f, VoiceOrbMotion.localAquaBoost(0f))
        // on the phone: a hairline that shimmers between 0.45 and 0.75, never solid
        val alphas = (0 until 200).map { VoiceOrbMotion.localRingAlpha(1f, it * 0.01f, dark = true) }
        assertTrue(alphas.min() >= 0.44f && alphas.max() <= 0.76f, "${alphas.min()}..${alphas.max()}")
        assertTrue(alphas.max() - alphas.min() > 0.2f)
        assertTrue(VoiceOrbMotion.localRingAlpha(1f, 0.5f, dark = false) < VoiceOrbMotion.localRingAlpha(1f, 0.5f, dark = true))
        // slower plasma and a little more aqua
        assertEquals(0.65f, VoiceOrbMotion.plasmaSpeed(1f), 1e-4f)
        assertEquals(0.3f, VoiceOrbMotion.localAquaBoost(1f), 1e-4f)
        assertTrue(VoiceOrbMotion.LOCAL_RING_SCALE in 0.6f..0.85f)
    }
}
