// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.ui

import io.github.enricof64.eri.ui.components.ConicMath
import kotlin.math.abs
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

/** The orb's conic fill: same colours as before, and no seam where the angle wraps 360°→0°. */
class ConicMathTest {
    private val amber = 0xFFF4B860.toInt()
    private val lilac = 0xFFB3A6FF.toInt()
    private val aqua = 0xFF7FD6C8.toInt()
    private val colors = intArrayOf(amber, lilac, aqua, amber)

    private fun dist(a: Int, b: Int): Int =
        abs((a shr 16 and 0xFF) - (b shr 16 and 0xFF)) + abs((a shr 8 and 0xFF) - (b shr 8 and 0xFF)) + abs((a and 0xFF) - (b and 0xFF))

    @Test fun stopsLandWhereTheSweepHadThem() {
        assertEquals(amber, ConicMath.colorAt(0f, colors))
        assertTrue(dist(lilac, ConicMath.colorAt(1f / 3f, colors)) <= 3)
        assertTrue(dist(aqua, ConicMath.colorAt(2f / 3f, colors)) <= 3)
        assertEquals(amber, ConicMath.colorAt(1f, colors), "one full turn is the start again")
        assertEquals(ConicMath.colorAt(0.25f, colors), ConicMath.colorAt(-0.75f, colors))
    }

    @Test fun noSeamAcrossTheWrap() {
        assertTrue(dist(ConicMath.colorAt(0.999f, colors), ConicMath.colorAt(0.001f, colors)) <= 6)
        // in the bitmap: neighbours just above and below the +x axis are almost the same colour
        val n = 64
        val px = IntArray(n * n)
        ConicMath.fill(px, n, colors)
        val row = n / 2
        for (x in n / 2 + 2 until n) {
            val above = px[(row - 1) * n + x]
            val below = px[row * n + x]
            assertTrue(dist(above, below) < 40, "seam at x=$x: ${Integer.toHexString(above)} vs ${Integer.toHexString(below)}")
        }
        // and every pixel is opaque
        assertTrue(px.all { it ushr 24 == 0xFF })
    }
}
