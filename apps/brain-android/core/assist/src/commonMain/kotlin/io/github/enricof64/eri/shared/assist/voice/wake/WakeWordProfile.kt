// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.assist.voice.wake

import io.github.enricof64.eri.shared.assist.voice.offline.VoicePacks
import io.github.enricof64.eri.shared.assist.voice.offline.WakeWordSpec
import io.github.enricof64.eri.shared.net.WakeTuningWire
import io.github.enricof64.eri.shared.net.WakeWordSpecWire
import io.github.enricof64.eri.shared.net.WakeWordWire
import kotlinx.serialization.Serializable

/**
 * What enrolment leaves behind on the phone: the name and the tuned trigger strength. NO audio and NO voice
 * embedding (the speaker-ID profile has its own enrolment and sync). On the server it is the `wakeWord` half
 * of the voice-profile document (docs/dev/voice-profile.md): name, consent time, `tuning`, no samples. The
 * server builds the keyword lines from the name plus `tuning`; offline the phone builds the same lines itself.
 * User-scoped, opt-in, never indexed by the Brain.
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

    /** The server's `wakeWord` half. Consent was given at enrolment, so [enrolledAt] is the consent time. */
    fun toWire(): WakeWordWire = WakeWordWire(name = name, consentAt = enrolledAt, tuning = WakeTuningWire(boost, threshold))

    companion object {
        const val MODEL_ID = "kws-zipformer-gigaspeech-3.3M-2024-01-01"

        /** Status of a profile that came from another device: the server does not carry how well it was heard. */
        const val SYNCED = "SYNCED"

        /** From the server's half; null when it has no usable tuning (then this device cannot reproduce it). */
        fun fromWire(w: WakeWordWire): WakeWordProfile? {
            val t = w.tuning ?: return null
            return WakeWordProfile(w.name, t.boost, t.threshold, SYNCED, w.consentAt)
        }

        fun of(name: String, r: TuneResult, now: Long): WakeWordProfile? =
            if (r.status == TuneStatus.FAILED) null
            else WakeWordProfile(name, r.params.boost, r.params.threshold, r.status.name, now)
    }
}

/** The wake word the app listens for, and why. */
data class ResolvedWakeWord(val spec: WakeWordSpec, val custom: Boolean, val staleReason: StaleReason? = null)

enum class StaleReason { NAME_CHANGED, MODEL_CHANGED, NOT_GENERATABLE }

/** The server's keyword spec for the current name, cached on the phone (see `GET /v1/me/wake-word`). */
@Serializable
data class CachedServerSpec(val name: String, val label: String, val keywords: String, val enrolled: Boolean, val bpeSha256: String) {
    companion object {
        /** Null when the server has nothing to give (platform name, or no keywords). */
        fun of(w: WakeWordSpecWire): CachedServerSpec? {
            val k = w.keywords ?: return null
            if (w.source != "custom" || k.isBlank() || w.name.isBlank()) return null
            return CachedServerSpec(w.name, w.label, k, w.enrolled, w.pack?.bpeSha256.orEmpty())
        }
    }
}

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
        server: CachedServerSpec? = null,
        /** sha256 of the `bpe.model` on this phone; the server's lines are used only if it matches theirs. */
        localBpeSha256: String? = null,
    ): ResolvedWakeWord {
        if (profile == null || currentName.isNullOrBlank()) return ResolvedWakeWord(fallback, false)
        if (profile.modelId != WakeWordProfile.MODEL_ID) return ResolvedWakeWord(fallback, false, StaleReason.MODEL_CHANGED)
        if (!sameName(currentName, profile.name)) return ResolvedWakeWord(fallback, false, StaleReason.NAME_CHANGED)
        // The server generates the lines (single source of truth) and already applies the person's tuning;
        // trusted only for this name, an enrolled person, and the very same vocabulary file.
        if (server != null && server.enrolled && sameName(server.name, currentName) &&
            server.bpeSha256.isNotEmpty() && server.bpeSha256.equals(localBpeSha256, ignoreCase = true)
        ) return ResolvedWakeWord(WakeWordSpec(GeneratedWakeWord.CUSTOM_ID, server.label, server.keywords), true)
        if (tokenizer == null) return ResolvedWakeWord(fallback, false)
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
