// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.needsyou

/**
 * The pure rules of the «Needs you» card (brain-assist SPEC §421), tested on the JVM: when it is drawn at all, which
 * rows, how many are left out.
 */
object NeedsYouRules {
    /** Rows on the Today card; the server's cap is 12, the rest is «+N more». */
    const val VISIBLE = 3

    /** Never an empty card: nothing is drawn for `count = 0`, and a payload with a count but no row has nothing to say. */
    fun shown(card: NeedsYou?): Boolean = card != null && card.count > 0 && card.items.any { it.title.isNotBlank() }

    /** The rows drawn: those with a title, the most urgent first (the server's order), at most [VISIBLE]. */
    fun rows(card: NeedsYou): List<NeedsYouItem> = card.items.filter { it.title.isNotBlank() }.take(VISIBLE)

    /** How many waiting things the card does not list (the true count minus the rows drawn). */
    fun more(card: NeedsYou): Int = (card.count - rows(card).size).coerceAtLeast(0)

    /** The server could not read some sources: say so, a gap is never «nothing waiting». */
    fun partial(card: NeedsYou): Boolean = card.degraded.isNotEmpty()

    fun warning(item: NeedsYouItem): Boolean = item.severity == "warning"

    /** Whether any listed item is a warning (the collapsed drawer row shows a rose dot). */
    fun anyWarning(card: NeedsYou): Boolean = card.items.any { it.title.isNotBlank() && warning(it) }

    /**
     * What the screen keeps after a read: the server's answer (`null` = it stopped offering the card, so the card goes),
     * or, when the read FAILED, what was shown before: «could not load» is never «nothing waiting».
     */
    fun afterRead(shown: NeedsYou?, read: Result<NeedsYou?>): NeedsYou? = if (read.isSuccess) read.getOrNull() else shown
}
