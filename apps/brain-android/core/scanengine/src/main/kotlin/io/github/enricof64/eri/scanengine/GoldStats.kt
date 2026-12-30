// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.scanengine

import java.io.File
import kotlin.math.ceil

/**
 * Pure helpers of the private-corpus evaluation (`GoldCorpusEval`, run by `scripts/scan-eval/run-gold.sh`): the aggregates that are
 * allowed to be printed, and the guard that keeps the corpus out of the repository. Nothing here knows a file name or a photo.
 */
object GoldStats {
    /**
     * One photo. [detected] is whether a quad came back; [iou] is its overlap with the hand-checked corners and exists only for a photo
     * that HAS truth (null when there is none, and also null for a miss: tell them apart with [hasTruth]); [flagged] is the engine's
     * "check the corners" verdict.
     */
    class Case(val detected: Boolean, val iou: Double?, val ms: Long, val flagged: Boolean, val hasTruth: Boolean)

    class Aggregates(
        val cases: Int,
        val withTruth: Int,
        /** Share of ALL photos for which a quad came back. */
        val detectionRate: Double,
        /** Median IoU over the photos with truth; a miss counts as 0, so it cannot hide behind the detected ones. */
        val medianIou: Double,
        /** The IoU that 90% of the photos with truth reach or beat (the 10th percentile, the lower tail). */
        val p90Iou: Double,
        val shareAtLeast09: Double,
        /** Share of ALL photos the engine flagged for a look. */
        val flaggedRate: Double,
        val meanMs: Double,
        val p95Ms: Double,
    ) {
        /** The one line that is printed and sent to the shell: numbers only, no case and no file name. IoU fields read -1 when no photo has truth. */
        fun line(): String = String.format(
            java.util.Locale.ROOT,
            "cases=%d withTruth=%d detection=%.3f medianIoU=%.3f p90IoU=%.3f atLeast0.9=%.3f flagged=%.3f meanMs=%.0f p95Ms=%.0f",
            cases, withTruth, detectionRate, if (withTruth == 0) -1.0 else medianIou, if (withTruth == 0) -1.0 else p90Iou,
            if (withTruth == 0) -1.0 else shareAtLeast09, flaggedRate, meanMs, p95Ms,
        )
    }

    /** Detection, flag rate and latency over every photo; IoU statistics over the photos that have truth only. */
    fun aggregate(cases: List<Case>): Aggregates {
        if (cases.isEmpty()) return Aggregates(0, 0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
        val n = cases.size
        val scored = cases.filter { it.hasTruth }
        val ious = scored.map { it.iou ?: 0.0 }.sorted()
        val ms = cases.map { it.ms.toDouble() }.sorted()
        return Aggregates(
            cases = n,
            withTruth = scored.size,
            detectionRate = cases.count { it.detected }.toDouble() / n,
            medianIou = median(ious),
            p90Iou = lowerPercentile(ious, 0.10),
            shareAtLeast09 = if (scored.isEmpty()) 0.0 else ious.count { it >= 0.9 }.toDouble() / scored.size,
            flaggedRate = cases.count { it.flagged }.toDouble() / n,
            meanMs = ms.average(),
            p95Ms = upperPercentile(ms, 0.95),
        )
    }

    /** Median of an ascending list (mean of the two middle values for an even count). */
    fun median(sorted: List<Double>): Double {
        if (sorted.isEmpty()) return 0.0
        val m = sorted.size / 2
        return if (sorted.size % 2 == 1) sorted[m] else (sorted[m - 1] + sorted[m]) / 2
    }

    /** Value below which [fraction] of the (ascending) cases fall, nearest rank: the lower tail used for "90% of cases are at least this good". */
    fun lowerPercentile(sorted: List<Double>, fraction: Double): Double =
        if (sorted.isEmpty()) 0.0 else sorted[((sorted.size * fraction).toInt()).coerceIn(0, sorted.size - 1)]

    /** Nearest-rank percentile from the top of an ascending list (95th percentile of latencies). */
    fun upperPercentile(sorted: List<Double>, fraction: Double): Double =
        if (sorted.isEmpty()) 0.0 else sorted[(ceil(sorted.size * fraction).toInt() - 1).coerceIn(0, sorted.size - 1)]

    /**
     * True when [dir] is inside a git working tree (itself or any parent holds a `.git`). The private corpus must never be: a photo
     * of a real document committed by accident would be public. Symlinks are resolved first.
     */
    fun isInsideRepository(dir: File): Boolean {
        var d: File? = runCatching { dir.canonicalFile }.getOrDefault(dir.absoluteFile)
        while (d != null) {
            if (File(d, ".git").exists()) return true
            d = d.parentFile
        }
        return false
    }
}
