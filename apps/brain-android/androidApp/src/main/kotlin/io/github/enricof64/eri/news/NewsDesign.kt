package io.github.enricof64.eri.news

import kotlinx.datetime.toKotlinLocalTime

import io.github.enricof64.eri.brainshell.news.NewsSnapshot
import io.github.enricof64.eri.brainshell.news.NewsView

import io.github.enricof64.eri.shared.news.NewsLastEdition
import io.github.enricof64.eri.shared.news.NewsStory
import java.time.LocalTime

/**
 * The ERI News look (widget and in-app screen share it): navy «newspaper at
 * night» in dark, the same structure on paper in light. ARGB values, so the
 * widget (Glance day/night providers) and Compose read the same table.
 * Light text colours meet 4.5:1 on white and on [ground].
 */
data class NewsTokens(
    val ground: Long,
    val card: Long,
    val cardBorder: Long,
    /** The featured story's body block. */
    val featured: Long,
    val text: Long,
    val text2: Long,
    val text3: Long,
    val summary: Long,
    val accent: Long,
    val teal: Long,
    val peach: Long,
    val lilac: Long,
    val chipSelectedBg: Long,
    val chipSelectedText: Long,
    val chipText: Long,
    val chipBorder: Long,
    val divider: Long,
    val buttonBg: Long,
    val buttonIcon: Long,
    val footerBg: Long,
    val footerText: Long,
    val placeholderA: Long,
    val placeholderB: Long,
    val badgeBg: Long,
    val badgeText: Long,
) {
    /** The section label colours, picked by [NewsDesign.sectionTone]. */
    val tones: List<Long> get() = listOf(teal, accent, peach, lilac)
}

object NewsPalette {
    val Dark = NewsTokens(
        ground = 0xFF0B1020, card = 0xEB161B2E, cardBorder = 0x0FFFFFFF, featured = 0xFF1A2038,
        text = 0xFFEEF1FF, text2 = 0xFFA9B1D6, text3 = 0xFF8F98C2, summary = 0xFFB7BFE0,
        accent = 0xFF9FB0FF, teal = 0xFF86E3D0, peach = 0xFFF3B6A4, lilac = 0xFFC39BFF,
        chipSelectedBg = 0xFFE8ECFF, chipSelectedText = 0xFF141A33, chipText = 0xFFCFD5F5, chipBorder = 0x1FFFFFFF,
        divider = 0x0FFFFFFF, buttonBg = 0x12FFFFFF, buttonIcon = 0xFFDFE4FF,
        footerBg = 0x0DFFFFFF, footerText = 0xFFCFD5F5,
        placeholderA = 0xFF2A3352, placeholderB = 0xFF1C2340,
        badgeBg = 0xFFF2F2F2, badgeText = 0xFF111111,
    )

    val Light = NewsTokens(
        ground = 0xFFF5F6FB, card = 0xFFFFFFFF, cardBorder = 0x14121733, featured = 0xFFF1F3FA,
        text = 0xFF121733, text2 = 0xFF4B5376, text3 = 0xFF5F6789, summary = 0xFF4B5376,
        accent = 0xFF3D4FC4, teal = 0xFF0F766E, peach = 0xFFA84A28, lilac = 0xFF7A3FD1,
        chipSelectedBg = 0xFF121733, chipSelectedText = 0xFFFFFFFF, chipText = 0xFF2E3557, chipBorder = 0x29121733,
        divider = 0x14121733, buttonBg = 0x0F121733, buttonIcon = 0xFF2E3557,
        footerBg = 0x0A121733, footerText = 0xFF2E3557,
        placeholderA = 0xFFE3E7F5, placeholderB = 0xFFD3D9EE,
        badgeBg = 0xFF121733, badgeText = 0xFFFFFFFF,
    )

    fun of(dark: Boolean): NewsTokens = if (dark) Dark else Light
}

/** Pure layout decisions of the redesign (unit-tested in NewsDesignTest). */
object NewsDesign {
    /** The featured story and the list under it, in the grouped (section) order. */
    data class Page(val featured: NewsStory?, val rest: List<NewsStory>)

    fun page(s: NewsSnapshot, filter: String?): Page {
        val grouped = NewsView.grouped(s, filter)
        val all = if (filter != null && NewsView.topicsOf(s, filter).isNotEmpty()) {
            // Re-order by topic groups when filter has topics
            val topics = NewsView.topicsOf(s, filter)
            val stories = grouped.flatMap { it.stories }
            NewsView.topicGroups(stories, topics).flatMap { it.stories }
        } else {
            grouped.flatMap { it.stories }
        }
        return Page(all.firstOrNull(), all.drop(1))
    }

    /**
     * The coloured section label over each item of [rest]: shown when its section
     * differs from the story above it (the featured one counts); none inside a
     * single-section filter.
     */
    fun sectionLabels(featured: NewsStory?, rest: List<NewsStory>, filter: String?): List<String?> {
        if (filter != null) return rest.map { null }
        var prev = featured?.section?.ifBlank { "Altro" }
        return rest.map { st ->
            val sec = st.section.ifBlank { "Altro" }
            val label = if (sec != prev) sec.uppercase() else null
            prev = sec
            label
        }
    }

    /** Distinct named feeds behind a story. */
    fun sourceCount(story: NewsStory): Int =
        story.sources.map { it.feed }.filter { it.isNotBlank() }.distinct().size

    /** «Financial Times · 2 h · 3 fonti» (the count only when several sources). */
    fun meta(story: NewsStory, nowMs: Long): String {
        val feed = story.sources.firstOrNull { it.feed.isNotBlank() }?.feed.orEmpty()
        val n = sourceCount(story)
        return listOf(feed, NewsView.ago(story.published, nowMs), if (n > 1) "$n fonti" else "")
            .filter { it.isNotBlank() }
            .joinToString(" · ")
    }

    /** The source badge: initials of the first two words, or the first two letters. */
    fun badge(feed: String): String {
        val words = feed.split(' ', '-', '_').filter { w -> w.any { it.isLetterOrDigit() } }
        val out = when {
            words.isEmpty() -> ""
            words.size == 1 -> words[0].filter { it.isLetterOrDigit() }.take(2)
            else -> words.take(2).mapNotNull { w -> w.firstOrNull { it.isLetterOrDigit() } }.joinToString("")
        }
        return out.uppercase()
    }

    /** «aggiornato 2 min fa»; "" before the first successful fetch. */
    fun updatedAgo(updatedAtMs: Long, nowMs: Long): String {
        if (updatedAtMs <= 0) return ""
        val mins = ((nowMs - updatedAtMs) / 60_000).coerceAtLeast(0)
        return when {
            mins < 1 -> "aggiornato ora"
            mins < 60 -> "aggiornato $mins min fa"
            mins < 24 * 60 -> "aggiornato ${mins / 60} h fa"
            else -> "aggiornato ${mins / (24 * 60)} g fa"
        }
    }

    /** «Edizione della sera · aggiornato 2 min fa» (+ « · offline»). */
    fun subtitle(s: NewsSnapshot, now: LocalTime, nowMs: Long): String =
        listOf(
            NewsView.editionLabel(NewsView.edition(s.editions, now.toKotlinLocalTime())),
            updatedAgo(s.updatedAt, nowMs),
            if (s.failed) "offline" else "",
        ).filter { it.isNotBlank() }.joinToString(" · ")

    /** «sera» / «mattino» for the medium header, null without editions. */
    fun editionShort(key: String?): String? = when (key) {
        "morning" -> "mattino"
        "evening" -> "sera"
        else -> null
    }

    /** Unread visible stories (all sections). */
    fun unreadCount(s: NewsSnapshot): Int = NewsView.visible(s, null).count { it.state != "read" }

    /** «News · 3 nuove» on the small widget. */
    fun smallHeader(s: NewsSnapshot): String {
        val n = unreadCount(s)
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
        if (s.conversationId.isNullOrBlank()) return null
        val n = minOf(NewsView.visible(s, null).size, s.digestMax.coerceIn(3, 15))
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

    /** A stable index into [NewsTokens.tones] for a section name. */
    fun sectionTone(section: String): Int =
        Math.floorMod(section.lowercase().fold(0) { h, c -> h * 31 + c.code }, 4)

    /**
     * Labels for stories in page order: returns a list of the same size as stories.
     * All null when filter == null, or the section has no topics, or no story has a configured topic.
     * Otherwise: the label at the first story of each group (topic UPPERCASED for topic groups,
     * and "ALTRO IN ${filter.uppercase()}" for rest group when a topic group precedes it); null elsewhere.
     */
    fun topicLabels(s: NewsSnapshot, filter: String?, stories: List<NewsStory>): List<String?> {
        if (filter == null) return stories.map { null }
        val topics = NewsView.topicsOf(s, filter)
        if (topics.isEmpty()) return stories.map { null }
        if (stories.isEmpty()) return emptyList()

        val groups = NewsView.topicGroups(stories, topics)
        val result = mutableListOf<String?>()
        for ((i, group) in groups.withIndex()) {
            for ((j, story) in group.stories.withIndex()) {
                val topic = group.topic
                val label = if (j == 0) {
                    if (topic != null) topic.uppercase()
                    else if (i > 0) "ALTRO IN ${filter.uppercase()}" else null
                } else null
                result.add(label)
            }
        }
        return result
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
