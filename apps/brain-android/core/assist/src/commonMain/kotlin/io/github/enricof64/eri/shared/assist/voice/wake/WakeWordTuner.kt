// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.assist.voice.wake

enum class TuneStatus { VERIFIED, MARGINAL, FAILED }

/** [hits] of [samples] triggered with [params]. */
data class TuneResult(val status: TuneStatus, val params: KwsParams, val hits: Int, val samples: Int)

/**
 * Offline tuning on the person's own recordings. The detector is injected (on the phone it runs the KWS over
 * the recorded PCM), so this is plain, testable logic. Rules:
 * - starts from the phrase class's measured values and only ever gets MORE sensitive, never stricter;
 * - stays inside [KwsParams] bounds: no setting past them, whatever the samples say;
 * - the strictest setting that hears every sample wins (fewest false alarms);
 * - a setting that also fires on [controlAudio] (ambient noise or other speech recorded alongside) is skipped.
 * No hit on enough samples = [TuneStatus.FAILED]: the caller keeps «Hey ERI».
 */
object WakeWordTuner {
    private val BOOSTS = listOf(1.5, 2.0, 2.5, 3.0, 3.5, 4.0)
    private val THRESHOLDS = listOf(0.30, 0.20, 0.15, 0.10, 0.08, 0.05, 0.03)

    /** At least this many of the samples must be heard for a [TuneStatus.MARGINAL] result. */
    const val MARGINAL_FRACTION = 2.0 / 3.0

    /** The settings tried, strictest first, none stricter than [base]. */
    fun candidates(base: KwsParams): List<KwsParams> =
        BOOSTS.flatMap { b -> THRESHOLDS.map { t -> KwsParams(b, t) } }
            .filter { it.looseness >= base.looseness - 1e-9 }
            .sortedWith(compareBy({ it.looseness }, { it.boost }))

    /**
     * @param hears true when [params] makes the keyword fire on sample [index] (0 until [samples]).
     * @param fires true when [params] fires on the control audio (a false alarm); null = no control audio.
     */
    fun tune(
        base: KwsParams,
        samples: Int,
        hears: (KwsParams, Int) -> Boolean,
        fires: ((KwsParams) -> Boolean)? = null,
    ): TuneResult {
        require(samples > 0) { "no samples" }
        var best: TuneResult? = null
        for (p in candidates(base)) {
            if (fires != null && fires(p)) continue
            val hits = (0 until samples).count { hears(p, it) }
            if (hits == samples) return TuneResult(TuneStatus.VERIFIED, p, hits, samples)
            // the first (strictest) setting that reaches the best count so far
            if (best == null || hits > best.hits) best = TuneResult(TuneStatus.FAILED, p, hits, samples)
        }
        val b = best ?: return TuneResult(TuneStatus.FAILED, base, 0, samples)
        val status = if (b.hits.toDouble() / samples >= MARGINAL_FRACTION && b.hits > 0) TuneStatus.MARGINAL else TuneStatus.FAILED
        return b.copy(status = status)
    }
}
