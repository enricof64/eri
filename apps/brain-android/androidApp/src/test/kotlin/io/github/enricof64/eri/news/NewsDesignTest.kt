package io.github.enricof64.eri.news

import io.github.enricof64.eri.shared.news.NewsEdition
import io.github.enricof64.eri.shared.news.NewsSource
import io.github.enricof64.eri.shared.news.NewsStory
import java.time.LocalTime
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

class NewsDesignTest {
    private fun story(id: Long, section: String, vararg feeds: String, state: String = "new") =
        NewsStory(id = id, title = "Story $id", section = section, state = state,
            sources = feeds.map { NewsSource(feed = it) })

    private val snap = NewsSnapshot(
        profileId = "p",
        stories = listOf(story(1, "World", "Feed A", "Feed B"), story(2, "World", "Feed A"),
            story(3, "Tech", "Feed C"), story(4, "Tech", "Feed C", state = "read")),
        sections = listOf("World", "Tech"),
        editions = listOf(NewsEdition("morning", "08:30"), NewsEdition("evening", "19:00")),
        conversationId = "conv-1",
        digestMax = 3,
    )

    @Test
    fun pageSplitsFeaturedAndRestInSectionOrder() {
        val p = NewsDesign.page(snap, null)
        assertEquals(1L, p.featured?.id)
        assertEquals(listOf(2L, 3L, 4L), p.rest.map { it.id })
        val tech = NewsDesign.page(snap, "Tech")
        assertEquals(3L, tech.featured?.id)
        assertEquals(listOf(4L), tech.rest.map { it.id })
        assertNull(NewsDesign.page(snap, "Sport").featured)
    }

    @Test
    fun sectionLabelsOnlyWhenTheSectionChanges() {
        val p = NewsDesign.page(snap, null)
        assertEquals(listOf(null, "TECH", null), NewsDesign.sectionLabels(p.featured, p.rest, null))
        assertEquals(listOf(null, null, null), NewsDesign.sectionLabels(p.featured, p.rest, "World"))
    }

    @Test
    fun metaCountsSourcesOnlyWhenSeveral() {
        val now = 10_000_000_000L
        val s = story(9, "World", "Feed A", "Feed B", "Feed A").copy(published = now / 1000 - 2 * 3600)
        assertEquals("Feed A · 2 h · 2 fonti", NewsDesign.meta(s, now))
        assertEquals("Feed C", NewsDesign.meta(story(8, "Tech", "Feed C"), now))
        assertEquals(2, NewsDesign.sourceCount(s))
    }

    @Test
    fun badgeInitials() {
        assertEquals("FT", NewsDesign.badge("Financial Times"))
        assertEquals("AN", NewsDesign.badge("ANSA"))
        assertEquals("IP", NewsDesign.badge("Il Post"))
        assertEquals("", NewsDesign.badge(" "))
    }

    @Test
    fun subtitleAndUpdatedAgo() {
        val now = 1_000_000_000L
        assertEquals("", NewsDesign.updatedAgo(0, now))
        assertEquals("aggiornato ora", NewsDesign.updatedAgo(now - 10_000, now))
        assertEquals("aggiornato 2 min fa", NewsDesign.updatedAgo(now - 120_000, now))
        assertEquals("aggiornato 3 h fa", NewsDesign.updatedAgo(now - 3 * 3_600_000, now))
        val s = snap.copy(updatedAt = now - 120_000, failed = true)
        assertEquals("Edizione della sera · aggiornato 2 min fa · offline",
            NewsDesign.subtitle(s, LocalTime.of(20, 0), now))
    }

    @Test
    fun footerNeedsTheConversationAndIsCappedByTheEdition() {
        assertEquals("La newsletter della sera è pronta · 3 notizie", NewsDesign.footer(snap, LocalTime.of(20, 0)))
        assertEquals("La newsletter del mattino è pronta · 3 notizie", NewsDesign.footer(snap, LocalTime.of(9, 0)))
        assertNull(NewsDesign.footer(snap.copy(conversationId = null), LocalTime.of(20, 0)))
        assertNull(NewsDesign.footer(snap.copy(stories = emptyList()), LocalTime.of(20, 0)))
    }

    @Test
    fun smallHeaderCountsUnread() {
        assertEquals("News · 3 nuove", NewsDesign.smallHeader(snap))
        assertEquals("News", NewsDesign.smallHeader(snap.copy(stories = emptyList())))
    }

    @Test
    fun sectionToneIsStableAndInRange() {
        assertEquals(NewsDesign.sectionTone("Tech"), NewsDesign.sectionTone("tech"))
        listOf("", "World", "Tech", "Economia", "Sport").forEach {
            assertTrue(NewsDesign.sectionTone(it) in 0..3)
        }
    }

    /** WCAG relative luminance of an opaque ARGB colour. */
    private fun lum(argb: Long): Double {
        fun ch(v: Long): Double {
            val c = v / 255.0
            return if (c <= 0.03928) c / 12.92 else Math.pow((c + 0.055) / 1.055, 2.4)
        }
        return 0.2126 * ch(argb shr 16 and 0xFF) + 0.7152 * ch(argb shr 8 and 0xFF) + 0.0722 * ch(argb and 0xFF)
    }

    private fun contrast(a: Long, b: Long): Double {
        val (x, y) = lum(a) to lum(b)
        return (maxOf(x, y) + 0.05) / (minOf(x, y) + 0.05)
    }

    @Test
    fun lightPaletteTextMeetsAaOnCardAndGround() {
        val t = NewsPalette.Light
        listOf(t.text, t.text2, t.text3, t.summary, t.accent, t.footerText, t.chipText).plus(t.tones).forEach { fg ->
            assertTrue(contrast(fg, t.card) >= 4.5, "0x${fg.toString(16)} on card")
            assertTrue(contrast(fg, t.ground) >= 4.5, "0x${fg.toString(16)} on ground")
            assertTrue(contrast(fg, t.featured) >= 4.5, "0x${fg.toString(16)} on featured")
        }
        assertTrue(contrast(t.chipSelectedText, t.chipSelectedBg) >= 4.5)
        assertTrue(contrast(t.badgeText, t.badgeBg) >= 4.5)
    }

    @Test
    fun darkPaletteTextMeetsAaOnTheFeaturedBlock() {
        val t = NewsPalette.Dark
        listOf(t.text, t.text2, t.text3, t.summary, t.accent, t.footerText, t.chipText).plus(t.tones).forEach { fg ->
            assertTrue(contrast(fg, t.featured) >= 4.5, "0x${fg.toString(16)} on featured")
            assertTrue(contrast(fg, t.ground) >= 4.5, "0x${fg.toString(16)} on ground")
        }
        assertTrue(contrast(t.chipSelectedText, t.chipSelectedBg) >= 4.5)
    }
}
