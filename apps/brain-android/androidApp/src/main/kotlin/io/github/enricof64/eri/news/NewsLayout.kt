// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.news

/**
 * Which widget layout a size gets.
 */
enum class NewsLayout {
    /** top 3 titles */
    SMALL,

    /** flat scrollable list: title + source · time */
    MEDIUM,

    /** full page: grouped by section, one-line summary, thumbnail, quick actions */
    LARGE;

    companion object {
        // the SizeMode.Responsive breakpoints used by the widget (dp)
        const val MEDIUM_W = 250f
        const val MEDIUM_H = 180f
        const val LARGE_W = 250f
        const val LARGE_H = 300f

        fun forSize(widthDp: Float, heightDp: Float): NewsLayout = when {
            widthDp >= LARGE_W && heightDp >= LARGE_H -> LARGE
            widthDp >= MEDIUM_W && heightDp >= MEDIUM_H -> MEDIUM
            else -> SMALL
        }
    }
}
