// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.news

import io.github.enricof64.eri.brainshell.news.NewsDesign
import io.github.enricof64.eri.brainshell.news.NewsSnapshot
import io.github.enricof64.eri.brainshell.news.NewsView
import io.github.enricof64.eri.shared.news.NewsLastEdition
import io.github.enricof64.eri.shared.news.NewsStory
import java.time.LocalTime
import kotlinx.datetime.toKotlinLocalTime

/**
 * The widget's sentences (Italian only) and its chip layout. The look and the layout decisions are `NewsDesign` in `:core:brainshell`,
 * the in-app screen says all of this from resources.
 */
object NewsText {
    /** «Financial Times · 2 h · 3 fonti» (the count only when several sources). */
    fun meta(story: NewsStory, nowMs: Long): String {
        val feed = NewsDesign.firstFeed(story)
        val n = NewsDesign.sourceCount(story)
        return listOf(feed, ago(story.published, nowMs), if (n > 1) "$n fonti" else "")
            .filter { it.isNotBlank() }
            .joinToString(" · ")
    }

    /** «aggiornato 2 min fa»; "" before the first successful fetch. */
    fun updatedAgo(updatedAtMs: Long, nowMs: Long): String {
        if (updatedAtMs <= 0) return ""
        return when (val a = NewsView.ageOfMs((nowMs - updatedAtMs).coerceAtLeast(0), yesterday = false)) {
            NewsView.Age.Now, null -> "aggiornato ora"
            is NewsView.Age.Minutes -> "aggiornato ${a.n} min fa"
            is NewsView.Age.Hours -> "aggiornato ${a.n} h fa"
            NewsView.Age.Yesterday -> "aggiornato 1 g fa" // not produced with yesterday = false
            is NewsView.Age.Days -> "aggiornato ${a.n} g fa"
        }
    }

    /** «ora», «5 min», «3 h», «ieri», «3 g»; "" when unknown. */
    fun ago(publishedSec: Long?, nowMs: Long): String = when (val a = NewsView.age(publishedSec, nowMs)) {
        null -> ""
        NewsView.Age.Now -> "ora"
        is NewsView.Age.Minutes -> "${a.n} min"
        is NewsView.Age.Hours -> "${a.n} h"
        NewsView.Age.Yesterday -> "ieri"
        is NewsView.Age.Days -> "${a.n} g"
    }

    /** «Edizione del mattino» / «Edizione della sera» / «ERI News». */
    fun editionLabel(key: String?): String = when (key) {
        "morning" -> "Edizione del mattino"
        "evening" -> "Edizione della sera"
        else -> "ERI News"
    }

    /** «Edizione della sera · aggiornato 2 min fa» (+ « · offline»). */
    fun subtitle(s: NewsSnapshot, now: LocalTime, nowMs: Long): String =
        listOf(
            editionLabel(NewsView.edition(s.editions, now.toKotlinLocalTime())),
            updatedAgo(s.updatedAt, nowMs),
            if (s.failed) "offline" else "",
        ).filter { it.isNotBlank() }.joinToString(" · ")

    /** «sera» / «mattino» for the medium header, null without editions. */
    fun editionShort(key: String?): String? = when (key) {
        "morning" -> "mattino"
        "evening" -> "sera"
        else -> null
    }

    /** «News · 3 nuove» on the small widget. */
    fun smallHeader(s: NewsSnapshot): String {
        val n = NewsDesign.unreadCount(s)
        return when (n) {
            0 -> "News"
            1 -> "News · 1 nuova"
            else -> "News · $n nuove"
        }
    }

    /**
     * «La newsletter della sera è pronta · 8 notizie», or null when no newsletter
     * conversation exists yet. The count is the edition's size, capped by what is there.
     */
    fun footer(s: NewsSnapshot, now: LocalTime): String? {
        val n = NewsDesign.digestCount(s)
        if (n <= 0) return null
        val which = when (NewsView.edition(s.editions, now.toKotlinLocalTime())) {
            "morning" -> "La newsletter del mattino"
            "evening" -> "La newsletter della sera"
            else -> "La newsletter"
        }
        return "$which è pronta · $n ${if (n == 1) "notizia" else "notizie"}"
    }

    /** «Edizione del mattino» / «Edizione della sera» (+ «· ieri» or the date when not of [today]). */
    fun newsletterTitle(ed: NewsLastEdition, today: String): String {
        val base = when (ed.edition) {
            "morning" -> "Edizione del mattino"
            "evening" -> "Edizione della sera"
            else -> "Ultima edizione"
        }
        val yesterday = runCatching { java.time.LocalDate.parse(today).minusDays(1).toString() }.getOrNull()
        return when (ed.date) {
            today, "" -> base
            yesterday -> "$base · ieri"
            else -> "$base · ${ed.date}"
        }
    }

    // ── Chip layout for the Glance widget ────────────────────────────────────
    const val MORE_CHIP = "\u0000more"
    const val FOR_YOU_CHIP = ""

    data class ChipRows(val rows: List<List<String>>, val overflow: Boolean)

    fun chipWidthDp(label: String): Float = 28f + 7.2f * label.length

    /**
     * Greedy fill rows left to right: a chip goes on the current row if the row has < maxPerRow chips
     * and (sum of widths + gaps) ≤ widthDp, else a new row.
     * If everything fits in ≤ maxRows rows → overflow=false.
     * Otherwise: keep the first maxRows rows, remove chips from the end of the last row to make room
     * for MORE_CHIP, and if `selected` is not null and not among kept chips, replace the last
     * non-FOR_YOU chip of the last row with `selected` (removing more chips if needed).
     */
    fun chipRows(
        choices: List<String>,
        selected: String? = null,
        widthDp: Float,
        forYouLabel: String = "Per te",
        moreLabel: String = "Altre ▾",
        maxRows: Int = 2,
        maxPerRow: Int = 5,
        gapDp: Float = 8f,
    ): ChipRows {
        fun labelFor(chip: String): String = when (chip) {
            FOR_YOU_CHIP -> forYouLabel
            MORE_CHIP -> moreLabel
            else -> chip
        }

        val items = listOf(FOR_YOU_CHIP) + choices
        val widths = mutableMapOf<String, Float>()
        for (item in items) {
            widths[item] = chipWidthDp(labelFor(item))
        }
        if (selected != null) {
            widths[selected] = chipWidthDp(selected)
        }
        widths[MORE_CHIP] = chipWidthDp(moreLabel)

        fun rowWidth(r: List<String>): Float =
            r.fold(0f) { acc, c -> acc + widths.getValue(c) } + gapDp * (r.size - 1).coerceAtLeast(0)

        // Greedy fill
        val rows = mutableListOf<MutableList<String>>()
        var currentRow = mutableListOf<String>()
        for (chip in items) {
            if (currentRow.isEmpty() || (currentRow.size < maxPerRow && rowWidth(currentRow + chip) <= widthDp)) {
                currentRow.add(chip)
            } else {
                rows.add(currentRow)
                currentRow = mutableListOf(chip)
            }
        }
        if (currentRow.isNotEmpty()) rows.add(currentRow)

        if (rows.size <= maxRows) return ChipRows(rows.map { it.toList() }, false)

        // Overflow: the first maxRows rows; the last one makes room for the selected
        // section (when it would be hidden) and for MORE_CHIP.
        val kept = rows.take(maxRows).map { it.toMutableList() }
        val lastRow = kept.last()
        val sel = selected?.takeIf { s -> kept.none { s in it } }
        val tail = listOfNotNull(sel) + MORE_CHIP
        while (lastRow.isNotEmpty() &&
            (lastRow.size + tail.size > maxPerRow || rowWidth(lastRow + tail) > widthDp)
        ) {
            lastRow.removeAt(lastRow.lastIndex)
        }
        lastRow.addAll(tail)
        return ChipRows(kept.map { it.toList() }, true)
    }
}
