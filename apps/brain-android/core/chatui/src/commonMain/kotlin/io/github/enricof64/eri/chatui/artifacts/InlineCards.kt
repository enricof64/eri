// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.artifacts

import io.github.enricof64.eri.chat.conversation.UiMessage
import io.github.enricof64.eri.shared.history.ArtifactRef
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive

/**
 * OpenUI cards INSIDE the chat messages (#354): a `ui` artifact is the answer
 * itself, so the message list draws it (InlineCardView.kt) instead of a chip
 * that opens the viewer. Pure rules, unit-tested; every other artifact type
 * keeps its [ArtifactCard].
 *
 * The card runs in the same hardened WebView as the viewer
 * ([applyArtifactPolicy]: no network, no bridge, every navigation refused), its
 * follow-ups and actions travel on the same refused-navigation channel
 * ([ArtifactCardChannel]), bound to THAT card's page and artifact.
 */
object InlineCards {
    const val TYPE = "ui"
    /** WebViews of inline cards alive at once; the others show a snapshot. */
    const val MAX_ALIVE = 3
    const val MIN_DP = 72
    const val MAX_DP = 1200
    /** Height before the card is measured (skeleton). */
    const val START_DP = 220
    /** Rendered pages kept in memory (the oldest are dropped first). */
    const val MAX_CACHED = 24

    /**
     * Read by the app (`evaluateJavascript`), never by the page: the height of
     * the card's root in CSS px (= dp in a WebView with `width=device-width`).
     */
    const val MEASURE_JS = "(function(){var r=document.getElementById('root');" +
        "return r?Math.ceil(Math.max(r.offsetHeight,r.scrollHeight)+r.offsetTop):0;})()"

    private val json = Json { isLenient = false }

    fun key(id: String, version: Int, theme: String) = "$id@$version/$theme"

    fun isInline(ref: ArtifactRef) = ref.type == TYPE

    /** A card is being written: `mostra_ui` running in a streaming answer that has no card yet. */
    fun pending(m: UiMessage): Boolean =
        m.streaming && m.artifacts.none(::isInline) &&
            m.steps.any { it.kind == "tool" && it.name == "mostra_ui" && it.status == "running" }

    /**
     * The height to give the card for what `evaluateJavascript` returned (a
     * number as JSON, or `null`), within [MIN_DP] and [maxDp]; null when the
     * answer is not a positive number.
     */
    fun heightDp(reported: String?, maxDp: Int = MAX_DP): Int? {
        val n = reported?.trim()?.trim('"')?.toDoubleOrNull() ?: return null
        if (n.isNaN() || n <= 0) return null
        return kotlin.math.ceil(n).toInt().coerceIn(MIN_DP, maxOf(MIN_DP, maxDp))
    }

    /** The cap for a screen [screenHeightDp] tall: [MAX_DP] and ~85% of the screen. */
    fun maxDp(screenHeightDp: Int): Int = minOf(MAX_DP, maxOf(320, (screenHeightDp * 0.85f).toInt()))

    /** The card's own plain-text answer (`testo`), its fallback. */
    fun text(content: String): String = runCatching {
        ((json.parseToJsonElement(content) as? JsonObject)?.get("testo") as? JsonPrimitive)
            ?.takeIf { it.isString }?.content.orEmpty()
    }.getOrDefault("")

    /** [map] without its oldest entries beyond [max] (insertion order). */
    fun <V> trim(map: Map<String, V>, max: Int = MAX_CACHED): Map<String, V> =
        if (map.size <= max) map else LinkedHashMap<String, V>().apply { map.entries.drop(map.size - max).forEach { put(it.key, it.value) } }
}

/** One inline card's page. */
sealed interface InlineCardState {
    data object Loading : InlineCardState
    data class Ready(val html: String) : InlineCardState
    /** Not rendered: the card's plain text instead ([text], may be empty) and why. */
    data class Failed(val text: String, val error: String) : InlineCardState
}

/**
 * Which inline cards may have a live WebView: at most [max], the most recently
 * shown ones. A card that loses its slot keeps a snapshot until it gets one
 * again (shown again, or tapped).
 */
class InlineWebViewBudget(private val max: Int = InlineCards.MAX_ALIVE) {
    private val order = ArrayDeque<String>()
    private val _alive = MutableStateFlow<Set<String>>(emptySet())
    val alive: StateFlow<Set<String>> = _alive.asStateFlow()

    /** [key] is on screen (or tapped): it gets a slot. Returns the key that lost one, if any. */
    fun acquire(key: String): String? {
        order.remove(key)
        order.addLast(key)
        val evicted = if (order.size > max) order.removeFirst() else null
        _alive.value = order.toSet()
        return evicted
    }

    /** [key] left the screen: its WebView is gone. */
    fun release(key: String) {
        if (order.remove(key)) _alive.value = order.toSet()
    }
}
