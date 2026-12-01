// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.history

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

/**
 * How full a chat's context is (SPEC §34.4): `done.context` of a turn, the
 * `context` of `GET /v1/history/conversations/{cid}` (and of `…/context`, and
 * of the «Condensa ora» answer). The ring of the composer shows it.
 *
 * [condensed] means «this turn condensed» in `done`, «a summary is active» in
 * the conversation's copy; [uptoId] is the last stored message covered by the
 * summary: the divider «Conversazione condensata» goes right after it.
 */
@Serializable
data class ChatContext(
    @SerialName("used_tokens") val usedTokens: Long = 0,
    @SerialName("window_tokens") val windowTokens: Long = 0,
    /** 0..100; null = compute it from [usedTokens] / [windowTokens]. */
    val percent: Double? = null,
    /** Share of the window (0..1) where the server condenses by itself. */
    @SerialName("condense_at") val condenseAt: Double = DEFAULT_CONDENSE_AT,
    val condensed: Boolean = false,
    val model: String? = null,
    /** `provider` (measured) | `estimate`. */
    val source: String? = null,
    val turns: Int? = null,
    /** Never measured: an estimate from the stored branch. */
    val estimated: Boolean = false,
    val condensations: Int = 0,
    /** Automatic condensation is on (CONTEXT_MODE=budget). */
    val auto: Boolean = true,
    @SerialName("summary_chars") val summaryChars: Int = 0,
    @SerialName("upto_id") val uptoId: String? = null,
) {
    /** 0..100, null when nothing is known (no window). */
    val pct: Double?
        get() = percent ?: if (windowTokens > 0) usedTokens * 100.0 / windowTokens else null

    companion object {
        const val DEFAULT_CONDENSE_AT = 0.75
    }
}

/** Answer of `POST /v1/history/conversations/{cid}/condense` («Condensa ora»). */
@Serializable
data class CondenseResult(
    val condensed: Boolean = false,
    @SerialName("dropped_turns") val droppedTurns: Int = 0,
    @SerialName("kept_turns") val keptTurns: Int = 0,
    @SerialName("summary_chars") val summaryChars: Int = 0,
    val context: ChatContext? = null,
)
