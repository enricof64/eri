package io.github.enricof64.eri.news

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
        val all = NewsView.grouped(s, filter).flatMap { it.stories }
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
            NewsView.editionLabel(NewsView.edition(s.editions, now)),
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
        val which = when (NewsView.edition(s.editions, now)) {
            "morning" -> "La newsletter del mattino"
            "evening" -> "La newsletter della sera"
            else -> "La newsletter"
        }
        return "$which è pronta · $n ${if (n == 1) "notizia" else "notizie"}"
    }

    /** A stable index into [NewsTokens.tones] for a section name. */
    fun sectionTone(section: String): Int =
        Math.floorMod(section.lowercase().fold(0) { h, c -> h * 31 + c.code }, 4)
}
