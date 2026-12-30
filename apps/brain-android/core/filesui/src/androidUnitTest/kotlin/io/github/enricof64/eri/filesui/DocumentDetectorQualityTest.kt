// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import io.github.enricof64.eri.filesui.scan.SobelDocumentDetector
import io.github.enricof64.eri.filesui.scan.SceneGenerator
import io.github.enricof64.eri.filesui.scan.cornerError
import io.github.enricof64.eri.filesui.scan.cornerErrorAnyLabel
import io.github.enricof64.eri.filesui.scan.toGray
import java.io.File
import kotlin.test.Test
import kotlin.test.assertTrue

/**
 * Quality report of the edge detector on GENERATED scenes only (no real document, no real camera): a sheet turned up to 25 degrees with
 * a perspective skew, on a noisy, unevenly lit background, at several contrasts. A scene counts as found when a quad comes back
 * and its mean corner error is under 2.5% of the picture diagonal. The numbers go to build/reports/scan-quality.txt.
 */
class DocumentDetectorQualityTest {
    private data class Row(val label: String, val n: Int, val found: Int, val ok: Int, val meanErr: Double, val maxErr: Double)

    @Test fun reportDetectionQuality() {
        val rows = ArrayList<Row>()
        // (contrast, noise, max turn in degrees, corner skew): the last three sets are deliberately harsh
        for ((contrast, noise, turn, skew) in listOf(
            listOf(110.0, 6.0, 25.0, 0.05), listOf(90.0, 10.0, 25.0, 0.05), listOf(60.0, 10.0, 25.0, 0.05), listOf(40.0, 8.0, 25.0, 0.05),
            listOf(90.0, 18.0, 25.0, 0.05), listOf(90.0, 10.0, 45.0, 0.05), listOf(90.0, 10.0, 25.0, 0.12), listOf(25.0, 25.0, 40.0, 0.10))) {
            var found = 0; var ok = 0; var sum = 0.0; var mx = 0.0; val n = 40
            for (seed in 1..n) {
                val sc = SceneGenerator(seed.toLong() * 31 + contrast.toLong()).scene(contrast = contrast.toInt(), noise = noise, maxTurnDeg = turn, skew = skew)
                val q = SobelDocumentDetector.detect(sc.image.toGray())
                if (q != null) {
                    found++
                    // a sheet turned 40 degrees or more has no clear top: any corner may come first. Below that a wrong label is a real error (the page would come out turned).
                    val e = if (turn >= 40.0) cornerErrorAnyLabel(q, sc.truth, 640, 480) else cornerError(q, sc.truth, 640, 480)
                    sum += e; if (e > mx) mx = e
                    if (e < 0.025) ok++
                }
            }
            rows.add(Row("c=${contrast.toInt()} noise=$noise turn=${turn.toInt()} skew=$skew", n, found, ok, if (found > 0) sum / found else 0.0, mx))
        }
        val text = buildString {
            appendLine("scene set                            n  found  within2.5%  meanErr%  maxErr%")
            for (r in rows) appendLine("%-36s %3d %6d %10d %9.2f %8.2f".format(r.label, r.n, r.found, r.ok, r.meanErr * 100, r.maxErr * 100))
        }
        println(text)
        File("build/reports").mkdirs(); File("build/reports/scan-quality.txt").writeText(text)
        // the easy and the medium sets must be reliable; the hard ones are reported, not asserted
        assertTrue(rows[0].ok >= 36 && rows[1].ok >= 34, text)
    }
}
