// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui.scan

import java.io.File
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class BlurGateAndEngineTest {
    private fun tmp(n: String) = File.createTempFile("blurgate-$n", ".jpg").also { it.deleteOnExit() }

    @Test fun sharpShotIsKeptAtOnce() {
        val g = BlurGate(120f)
        val f = tmp("a")
        assertEquals(BlurGate.Verdict.Keep(f, false), g.offer(f, 500f))
        assertTrue(f.exists())
    }

    @Test fun blurryShotsAreRetakenAndTheSharpestOfThemIsKeptFlagged() {
        val g = BlurGate(120f, maxAttempts = 3)
        val a = tmp("a"); val b = tmp("b"); val c = tmp("c")
        assertEquals(BlurGate.Verdict.Retake, g.offer(a, 30f))
        assertEquals(BlurGate.Verdict.Retake, g.offer(b, 80f))
        // a: replaced by the sharper b, so deleted; c is blurrier than b, so deleted
        assertFalse(a.exists())
        assertEquals(BlurGate.Verdict.Keep(b, true), g.offer(c, 50f))
        assertTrue(b.exists()); assertFalse(c.exists())
    }

    @Test fun aSharpRetakeDropsTheBlurryHoldover() {
        val g = BlurGate(120f)
        val a = tmp("a"); val b = tmp("b")
        assertEquals(BlurGate.Verdict.Retake, g.offer(a, 10f))
        assertEquals(BlurGate.Verdict.Keep(b, false), g.offer(b, 400f))
        assertFalse(a.exists()); assertTrue(b.exists())
    }

    @Test fun giveUpReturnsTheHoldoverOnce() {
        val g = BlurGate(120f)
        val a = tmp("a")
        g.offer(a, 10f)
        assertEquals(a, g.giveUp())
        assertEquals(null, g.giveUp())
    }

    @Test fun enginePixelCornersBecomeFractionsAndBack() {
        val q = OpenCvDocumentDetector.fractions(floatArrayOf(100f, 50f, 900f, 60f, 880f, 700f, 120f, 690f), 1000, 800)
        assertEquals(0.1, q.tl.x, 1e-6); assertEquals(0.0625, q.tl.y, 1e-6)
        assertEquals(0.88, q.br.x, 1e-6); assertEquals(0.875, q.br.y, 1e-6)
        val back = OpenCvDocumentDetector.pixels(q, 1000, 800)
        assertEquals(900f, back[2], 0.01f); assertEquals(690f, back[7], 0.01f)
    }

    @Test fun cornersOutsideThePictureAreClamped() {
        val q = OpenCvDocumentDetector.fractions(floatArrayOf(-5f, -5f, 1100f, 0f, 1100f, 900f, 0f, 900f), 1000, 800)
        assertEquals(0.0, q.tl.x); assertEquals(1.0, q.tr.x); assertEquals(1.0, q.br.y)
    }
}
