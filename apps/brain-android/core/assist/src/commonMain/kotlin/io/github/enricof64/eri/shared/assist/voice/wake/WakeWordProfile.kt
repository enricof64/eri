// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.assist.voice.wake

import io.github.enricof64.eri.shared.assist.voice.offline.VoicePacks
import io.github.enricof64.eri.shared.assist.voice.offline.WakeWordSpec
import kotlinx.serialization.Serializable

/**
 * What enrolment leaves behind: the name and the tuned trigger strength. NO audio and NO voice embedding
 * (the speaker-ID profile has its own enrolment and sync). Keyword lines are rebuilt on each device from the
 * name and these numbers, so the profile stays valid if the generator improves. User-scoped on the server,
 * opt-in, never indexed by the Brain.
 */
@Serializable
data class WakeWordProfile(
    /** The assistant name this was enrolled for, as written. A different current name makes it stale. */
    val name: String,
    val boost: Double,
    val threshold: Double,
    /** [TuneStatus] name: VERIFIED or MARGINAL (FAILED is never stored). */
    val status: String,
    val enrolledAt: Long,
    /** The KWS model it was tuned with: another model = start again. */
    val modelId: String = MODEL_ID,
    val version: Int = 1,
) {
    val params: KwsParams get() = KwsParams(boost, threshold)

    companion object {
        const val MODEL_ID = "kws-zipformer-gigaspeech-3.3M-2024-01-01"

        fun of(name: String, r: TuneResult, now: Long): WakeWordProfile? =
            if (r.status == TuneStatus.FAILED) null
            else WakeWordProfile(name, r.params.boost, r.params.threshold, r.status.name, now)
    }
}

/** The wake word the app listens for, and why. */
data class ResolvedWakeWord(val spec: WakeWordSpec, val custom: Boolean, val staleReason: StaleReason? = null)

enum class StaleReason { NAME_CHANGED, MODEL_CHANGED, NOT_GENERATABLE }

object WakeWordResolver {
    /**
     * [currentName]: the person's assistant name now (null or blank = none). The custom word applies only to
     * a profile enrolled for exactly this name and this model; until then «Hey ERI» stays (SPEC §178).
     * [fallback]: what to listen for otherwise (the person's choice among the built-in words).
     */
    fun resolve(
        currentName: String?,
        profile: WakeWordProfile?,
        tokenizer: KwsTokenizer?,
        fallback: WakeWordSpec = VoicePacks.WAKE_WORD,
    ): ResolvedWakeWord {
        if (profile == null || tokenizer == null || currentName.isNullOrBlank()) return ResolvedWakeWord(fallback, false)
        if (profile.modelId != WakeWordProfile.MODEL_ID) return ResolvedWakeWord(fallback, false, StaleReason.MODEL_CHANGED)
        if (!sameName(currentName, profile.name)) return ResolvedWakeWord(fallback, false, StaleReason.NAME_CHANGED)
        val g = WakeWordGenerator.generate(currentName, tokenizer) as? WakeWordGeneration.Ok
            ?: return ResolvedWakeWord(fallback, false, StaleReason.NOT_GENERATABLE)
        return ResolvedWakeWord(g.word.spec(profile.params), true)
    }

    fun sameName(a: String, b: String): Boolean {
        val x = WakeWordText.normalise(a) as? WakeWordText.Result.Ok ?: return false
        val y = WakeWordText.normalise(b) as? WakeWordText.Result.Ok ?: return false
        return x.text == y.text
    }
}
