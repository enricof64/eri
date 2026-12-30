// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.scanengine

import java.io.File
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class GoldStatsTest {
    /** A photo with truth: [iou] null = a miss. */
    private fun c(iou: Double?, ms: Long = 100, flagged: Boolean = false) = GoldStats.Case(iou != null, iou, ms, flagged, hasTruth = true)

    /** A photo without truth. */
    private fun noTruth(detected: Boolean, ms: Long = 100, flagged: Boolean = false) = GoldStats.Case(detected, null, ms, flagged, hasTruth = false)

    @Test fun aMissCountsAsZeroInTheMedianAndLowersDetection() {
        val a = GoldStats.aggregate(listOf(c(0.95), c(0.92), c(null), c(0.91), c(0.97)))
        assertEquals(5, a.cases)
        assertEquals(0.8, a.detectionRate, 1e-9)
        assertEquals(0.92, a.medianIou, 1e-9)
        assertEquals(0.0, a.p90Iou, 1e-9)            // 10% lower tail of five cases is the miss
        assertEquals(0.8, a.shareAtLeast09, 1e-9)
    }

    @Test fun evenCountMedianAveragesTheMiddle() {
        assertEquals(0.5, GoldStats.aggregate(listOf(c(0.4), c(0.6))).medianIou, 1e-9)
    }

    @Test fun flaggedAndLatency() {
        val a = GoldStats.aggregate(listOf(c(0.9, 100, true), c(0.9, 300), c(0.9, 200), c(0.9, 400)))
        assertEquals(0.25, a.flaggedRate, 1e-9)
        assertEquals(250.0, a.meanMs, 1e-9)
        assertEquals(400.0, a.p95Ms, 1e-9)
    }

    @Test fun photosWithoutTruthStillCountForDetectionFlagsAndTime() {
        val a = GoldStats.aggregate(listOf(noTruth(true, 100), noTruth(false, 300, true), noTruth(true, 200), noTruth(true, 400)))
        assertEquals(4, a.cases); assertEquals(0, a.withTruth)
        assertEquals(0.75, a.detectionRate, 1e-9)
        assertEquals(0.25, a.flaggedRate, 1e-9)
        assertEquals(250.0, a.meanMs, 1e-9)
        assertTrue(a.line().contains("withTruth=0") && a.line().contains("medianIoU=-1.000"), a.line())
    }

    @Test fun iouCountsOnlyThePhotosThatHaveTruth() {
        val a = GoldStats.aggregate(listOf(c(0.9), c(1.0), noTruth(true), noTruth(false)))
        assertEquals(4, a.cases); assertEquals(2, a.withTruth)
        assertEquals(0.75, a.detectionRate, 1e-9)     // 3 of the 4 photos got a quad
        assertEquals(0.95, a.medianIou, 1e-9)         // the two photos without truth do not dilute it
    }

    @Test fun emptyCorpusIsAllZeros() {
        val a = GoldStats.aggregate(emptyList())
        assertEquals(0, a.cases); assertEquals(0.0, a.detectionRate)
    }

    @Test fun theLinePrintsNumbersOnly() {
        val line = GoldStats.aggregate(listOf(c(0.9), c(0.8))).line()
        assertTrue(line.startsWith("cases=2 withTruth=2 detection=1.000 medianIoU=0.850"), line)
        assertFalse(line.contains('/') || line.contains(".jpg"))
    }

    @Test fun aFolderInsideAGitTreeIsRefused() {
        val root = kotlin.io.path.createTempDirectory("gold-test").toFile()
        try {
            val repo = File(root, "repo"); File(repo, ".git").mkdirs()
            val inside = File(repo, "docs/corpus"); inside.mkdirs()
            val outside = File(root, "private-corpus"); outside.mkdirs()
            assertTrue(GoldStats.isInsideRepository(inside))
            assertTrue(GoldStats.isInsideRepository(repo))
            assertFalse(GoldStats.isInsideRepository(outside))
        } finally { root.deleteRecursively() }
    }
}
