// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.ui

import io.github.enricof64.eri.shared.history.StyleOption

/**
 * The model picker's two sliders (reasoning, style) as a discrete scale: the stops the model offers, in slider order.
 * Pure and tested: it only maps a stop to a slider position and back; what is stored and sent stays the stop's own value
 * (the reasoning option id, the style id), exactly as before the sliders.
 *
 * A stop the model does not offer is simply not in [stops] (the server lists only what the model supports), so it
 * cannot be reached. With fewer than two stops there is nothing to slide: [adjustable] is false and the control is shown
 * disabled (the lone stop as a read-only value), or not at all when there is no stop.
 */
data class PickerSteps<T>(val stops: List<T>, val start: Int, val recommended: Int? = null) {
    val adjustable: Boolean get() = stops.size >= 2
    val last: Int get() = (stops.size - 1).coerceAtLeast(0)

    /** The slider's step count in Material's sense (stops between the two ends). */
    val steps: Int get() = (stops.size - 2).coerceAtLeast(0)

    /** The position showing [current]: its own; a value that is not a stop (stale, null) reads as [start]. */
    fun indexOf(current: T?): Int = stops.indexOf(current).takeIf { it >= 0 } ?: start

    /** The stop nearest to a raw slider [value] (a drag between two stops snaps to the closer one). */
    fun snap(value: Float): Int = if (stops.isEmpty()) 0 else value.let { if (it.isNaN()) start.toFloat() else it }.let {
        kotlin.math.floor(it + 0.5f).toInt().coerceIn(0, last)
    }

    /** The recommended stop's place along the track, 0..1, or null (no marker). */
    fun recommendedFraction(): Float? = recommended?.takeIf { adjustable && it in stops.indices }?.let { it.toFloat() / last }

    companion object {
        /** Reasoning: the options the model supports, in the server's order; starts (stale value) on the recommended one, else the first. */
        fun reasoning(options: List<String>, recommended: String?): PickerSteps<String> {
            val rec = options.indexOf(recommended).takeIf { it >= 0 }
            return PickerSteps(options, start = rec ?: 0, recommended = rec)
        }

        /** Style: the stops by id (most precise first); an unset style starts on the model's own default stop, else the middle one. */
        fun style(options: List<StyleOption>): PickerSteps<Int> {
            val sorted = options.distinctBy { it.id }.sortedBy { it.id }
            val ids = sorted.map { it.id }
            val def = sorted.indexOfFirst { it.isDefault }.takeIf { it >= 0 } ?: ids.indexOf(0).takeIf { it >= 0 } ?: (ids.size / 2)
            return PickerSteps(ids, start = def)
        }
    }
}
