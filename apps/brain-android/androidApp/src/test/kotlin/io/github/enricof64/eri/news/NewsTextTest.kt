// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.news

import io.github.enricof64.eri.brainshell.news.NewsDesign
import io.github.enricof64.eri.brainshell.news.NewsPalette
import io.github.enricof64.eri.brainshell.news.NewsSnapshot
import io.github.enricof64.eri.brainshell.news.NewsView

import io.github.enricof64.eri.shared.news.NewsEdition
import io.github.enricof64.eri.shared.news.NewsLastEdition
import io.github.enricof64.eri.shared.news.NewsSource
import io.github.enricof64.eri.shared.news.NewsStory
import java.time.LocalTime
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

class NewsTextTest {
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
    fun metaCountsSourcesOnlyWhenSeveral() {
        val now = 10_000_000_000L
        val s = story(9, "World", "Feed A", "Feed B", "Feed A").copy(published = now / 1000 - 2 * 3600)
        assertEquals("Feed A · 2 h · 2 fonti", NewsText.meta(s, now))
        assertEquals("Feed C", NewsText.meta(story(8, "Tech", "Feed C"), now))
        assertEquals(2, NewsDesign.sourceCount(s))
    }

    @Test
    fun subtitleAndUpdatedAgo() {
        val now = 1_000_000_000L
        assertEquals("", NewsText.updatedAgo(0, now))
        assertEquals("aggiornato ora", NewsText.updatedAgo(now - 10_000, now))
        assertEquals("aggiornato 2 min fa", NewsText.updatedAgo(now - 120_000, now))
        assertEquals("aggiornato 3 h fa", NewsText.updatedAgo(now - 3 * 3_600_000, now))
        val s = snap.copy(updatedAt = now - 120_000, failed = true)
        assertEquals("Edizione della sera · aggiornato 2 min fa · offline",
            NewsText.subtitle(s, LocalTime.of(20, 0), now))
    }

    @Test
    fun footerNeedsTheConversationAndIsCappedByTheEdition() {
        assertEquals("La newsletter della sera è pronta · 3 notizie", NewsText.footer(snap, LocalTime.of(20, 0)))
        assertEquals("La newsletter del mattino è pronta · 3 notizie", NewsText.footer(snap, LocalTime.of(9, 0)))
        assertNull(NewsText.footer(snap.copy(conversationId = null), LocalTime.of(20, 0)))
        assertNull(NewsText.footer(snap.copy(stories = emptyList()), LocalTime.of(20, 0)))
    }

    @Test
    fun smallHeaderCountsUnread() {
        assertEquals("News · 3 nuove", NewsText.smallHeader(snap))
        assertEquals("News", NewsText.smallHeader(snap.copy(stories = emptyList())))
    }

    @Test
    fun chipWidthDpFormula() {
        assertEquals(28f, NewsText.chipWidthDp(""))
        assertEquals(28f + 7.2f * 4, NewsText.chipWidthDp("Tech"))
        assertEquals(28f + 7.2f * 5, NewsText.chipWidthDp("World"))
    }

    @Test
    fun chipRowsEverythingFitsNoOverflow() {
        val choices = listOf("Tech", "World", "Sport")
        val result = NewsText.chipRows(choices, null, 300f, maxRows = 2)
        assertFalse(result.overflow)
        assertEquals(1, result.rows.size)
    }

    @Test
    fun chipRowsOverflowWith9ChipsAt300dp() {
        val choices = listOf("Tech", "World", "Sport", "Economia", "USA", "Italia", "Francia", "Germania", "Spagna")
        val result = NewsText.chipRows(choices, null, 300f, maxRows = 2, maxPerRow = 5)
        assertTrue(result.overflow)
        assertTrue(result.rows.size <= 2)
        result.rows.forEach { row ->
            assertTrue(row.size <= 5)
            val width = row.sumOf { chip ->
                val label = when (chip) { NewsText.FOR_YOU_CHIP -> "Per te"; NewsText.MORE_CHIP -> "Altre ▾"; else -> chip }
                NewsText.chipWidthDp(label).toDouble()
            } + (row.size - 1) * 8.0
            assertTrue(width <= 300.0, "Row width $width exceeds 300dp")
        }
        assertTrue(result.rows.last().contains(NewsText.MORE_CHIP))
    }

    @Test
    fun chipRowsSelectedHiddenSectionForcedVisible() {
        val choices = listOf("Tech", "World")
        val result = NewsText.chipRows(choices, "Sport", 150f, maxRows = 1, maxPerRow = 3)
        assertTrue(result.overflow)
        val allChips = result.rows.flatten()
        assertTrue(allChips.contains("Sport"), "Selected section 'Sport' should be visible")
        assertTrue(allChips.contains(NewsText.MORE_CHIP), "MORE_CHIP should be present")
    }

    @Test
    fun chipRowsKeepsHiddenSelectedOnTheLastRowBeforeMore() {
        val choices = listOf("Mondo", "Italia", "Economia", "Tecnologia", "Scienza", "Sport", "Cultura", "Salute")
        val r = NewsText.chipRows(choices, "Salute", 300f)
        assertTrue(r.overflow)
        assertEquals(2, r.rows.size)
        val last = r.rows.last()
        assertEquals(NewsText.MORE_CHIP, last.last())
        assertEquals("Salute", last[last.size - 2])
        assertEquals(NewsText.FOR_YOU_CHIP, r.rows.first().first())
        val none = NewsText.chipRows(choices, null, 300f)
        assertFalse(none.rows.flatten().contains("Salute"))
    }

    @Test
    fun chipRowsMaxPerRowRespected() {
        val choices = listOf("Tech", "World", "Sport", "Economia", "USA")
        val result = NewsText.chipRows(choices, null, 1000f, maxRows = 5, maxPerRow = 2)
        result.rows.forEach { row ->
            assertTrue(row.size <= 2, "Row size ${row.size} exceeds maxPerRow=2")
        }
    }


    @Test
    fun newsletterTitle() {
        val ed = NewsLastEdition(date = "2026-10-13", edition = "morning")
        assertEquals("Edizione del mattino", NewsText.newsletterTitle(ed, "2026-10-13"))
        assertEquals("Edizione della sera · ieri", NewsText.newsletterTitle(ed.copy(edition = "evening", date = "2026-10-12"), "2026-10-13"))
    }

    @Test
    fun editionLabel() {
        assertEquals("Edizione del mattino", NewsText.editionLabel("morning"))
        assertEquals("Edizione della sera", NewsText.editionLabel("evening"))
        assertEquals("ERI News", NewsText.editionLabel("unknown"))
        assertEquals("ERI News", NewsText.editionLabel(null))
    }

    @Test
    fun ago() {
        val now = 5000L
        assertEquals("", NewsText.ago(null, now))
        assertEquals("", NewsText.ago(0L, now))
        assertEquals("ora", NewsText.ago(4L, now)) // 1 sec ago
        assertEquals("5 min", NewsText.ago((now - 5 * 60_000) / 1000, now))
        assertEquals("3 h", NewsText.ago((now - 3 * 60 * 60_000) / 1000, now))
        assertEquals("ieri", NewsText.ago((now - 30 * 60 * 60_000) / 1000, now))
        assertEquals("3 g", NewsText.ago((now - 72 * 60 * 60_000) / 1000, now))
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
