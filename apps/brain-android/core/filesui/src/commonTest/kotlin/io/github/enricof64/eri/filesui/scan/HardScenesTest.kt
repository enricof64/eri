// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui.scan

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNotNull
import kotlin.test.assertTrue

/**
 * The pure-Kotlin fallback detector on harder GENERATED scenes (no real photo): light paper on a light table, a sheet turned 45
 * degrees, and a thumb covering one corner. The report line of each set is printed; the assertions are the floor that must hold.
 */
class HardScenesTest {
    private class Stat(val n: Int, val found: Int, val ok: Int, val meanErr: Double) {
        override fun toString() = "n=$n found=$found within2.5%=$ok meanErr%=${kotlin.math.round(meanErr * 10000) / 100}"
    }

    private fun run(n: Int = 30, seedBase: Long, make: (SceneGenerator) -> Scene, tol: Double = 0.025, anyLabel: Boolean = false): Stat {
        var found = 0; var ok = 0; var sum = 0.0
        for (i in 1..n) {
            val sc = make(SceneGenerator(seedBase + i * 17L))
            val q = SobelDocumentDetector.detect(sc.image.toGray()) ?: continue
            found++
            val e = if (anyLabel) cornerErrorAnyLabel(q, sc.truth, sc.image.width, sc.image.height) else cornerError(q, sc.truth, sc.image.width, sc.image.height)
            sum += e; if (e < tol) ok++
        }
        return Stat(n, found, ok, if (found > 0) sum / found else 0.0)
    }

    @Test fun lightPaperOnLightTable() {
        // (paper minus table in grey levels, table level, least scenes out of 30 that must be within 2.5%). The two lightest sets are
        // reported with a lower floor: a sheet only 25-35 levels brighter than the table is at the limit of what edges can show.
        for ((c, bg, floor) in listOf(Triple(60, 170.0, 29), Triple(45, 185.0, 28), Triple(35, 195.0, 20), Triple(25, 205.0, 22))) {
            val s = run(seedBase = 100L * c, make = { it.scene(contrast = c, bgLevel = bg, noise = 4.0, maxTurnDeg = 20.0) })
            println("light table contrast=$c bg=$bg: $s")
            assertTrue(s.found == s.n && s.ok >= floor, "light table contrast=$c: $s")
        }
    }

    @Test fun sheetTurnedFortyFiveDegrees() {
        // a sheet near 45 degrees has no top: any of its four corners may come first, so the error ignores the labelling
        for (t in listOf(45.0, -45.0, 40.0, 35.0)) {
            val s = run(seedBase = 7000L + t.toLong(), make = { it.scene(turnDeg = t, fit = true, contrast = 90, noise = 8.0, skew = 0.02) }, anyLabel = t >= 40.0 || t <= -40.0)
            println("turn=$t: $s")
            assertTrue(s.ok >= 28, "turn=$t: $s")
        }
    }

    @Test fun thumbOverOneCorner() {
        // the covered corner is put back where the two visible sides cross; within 8% of the diagonal counts (the corner itself is not seen)
        for (r in listOf(0.08, 0.14, 0.2)) {
            val s = run(seedBase = 900L, make = { it.scene(occludeCorner = r, contrast = 90, noise = 8.0, maxTurnDeg = 20.0, fit = true) }, tol = 0.08)
            println("thumb r=$r: $s")
            assertTrue(s.ok >= 28 && s.meanErr < 0.015, "thumb r=$r: $s")
        }
    }

    @Test fun extendedSidesPutAHiddenCornerBack() {
        // a square 100 x 100 with its top-left corner cut off along a chord of 20 px: the hull has five vertices, the sides still cross at (0,0)
        val hull = listOf(Pt(20.0, 0.0), Pt(100.0, 0.0), Pt(100.0, 100.0), Pt(0.0, 100.0), Pt(0.0, 20.0))
        val q = assertNotNull(SobelDocumentDetector.sidesQuad(hull))
        val tl = q[0]
        assertTrue(tl.dist(Pt(0.0, 0.0)) < 1e-6, "top-left $tl")
        assertTrue(q[2].dist(Pt(100.0, 100.0)) < 1e-6)
    }

    @Test fun noiseAloneStaysEmptyEvenWithTheSensitivePass() {
        val g = SceneGenerator(11)
        for (i in 0 until 10) assertEquals(null, SobelDocumentDetector.detect(g.scene(contrast = 0, noise = 20.0).image.toGray()))
    }
}
