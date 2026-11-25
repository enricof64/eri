package io.github.enricof64.eri.brainshell

import io.github.enricof64.eri.brainshell.sections.CropRect
import io.github.enricof64.eri.brainshell.sections.Lru
import io.github.enricof64.eri.brainshell.sections.NewsAction
import io.github.enricof64.eri.brainshell.sections.NewsRules
import io.github.enricof64.eri.brainshell.sections.centreCrop
import io.github.enricof64.eri.shared.news.NewsPage
import io.github.enricof64.eri.shared.news.NewsSource
import io.github.enricof64.eri.shared.news.NewsStory
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

class NewsRulesTest {
    private fun s(id: Long, section: String, rank: Double = 0.0, priority: Boolean = false, url: String = "https://x.org/$id", feed: String = "") =
        NewsStory(id = id, title = "t$id", url = url, section = section, rank = rank, priority = priority, sources = if (feed.isEmpty()) emptyList() else listOf(NewsSource(feed = feed, url = "https://src.org/$id")))

    private val page = NewsPage(
        sections = listOf("World", "Tech", "Sport"), prioritySections = listOf("Tech"),
        stories = listOf(s(1, "World", 5.0), s(2, "Tech", 1.0), s(3, "Tech", 9.0), s(4, "World", 7.0, priority = true), s(5, "Other", 2.0)),
    )

    @Test fun prioritySectionsComeFirstAndUnknownOnesAreKept() {
        assertEquals(listOf("Tech", "World", "Sport", "Other"), NewsRules.sections(page))
    }

    @Test fun storiesAreFilteredAndRankedWithPriorityFirst() {
        assertEquals(listOf(4L, 3L, 1L, 5L, 2L), NewsRules.stories(page, null).map { it.id })
        assertEquals(listOf(3L, 2L), NewsRules.stories(page, "Tech").map { it.id })
    }

    @Test fun aLinkIsHttpOnlyAndFallsBackToTheFirstSource() {
        assertEquals("https://x.org/1", NewsRules.link(s(1, "A")))
        assertEquals("https://src.org/2", NewsRules.link(s(2, "A", url = "", feed = "F")))
        assertNull(NewsRules.link(s(3, "A", url = "javascript:alert(1)")))
    }

    @Test fun metaIsSectionAndPublisher() {
        assertEquals("Tech · Wired", NewsRules.meta(s(1, "Tech", feed = "Wired")))
        assertEquals("Tech", NewsRules.meta(s(1, "Tech")))
    }

    // SPEC §501

    @Test fun onlyAStoryWithAnImageUrlAsksForAThumbnail() {
        assertTrue(NewsRules.hasImage(s(1, "A").copy(imageUrl = "https://img.example/1.jpg")))
        assertFalse(NewsRules.hasImage(s(2, "A")))
        assertFalse(NewsRules.hasImage(s(3, "A").copy(imageUrl = "  ")))
    }

    @Test fun theTopStoryIsFeaturedOnlyWhenItHasAnImage() {
        val withImage = s(1, "A").copy(imageUrl = "https://img.example/1.jpg")
        assertEquals(1L, NewsRules.featured(listOf(withImage, s(2, "A")))?.id)
        assertNull(NewsRules.featured(listOf(s(2, "A"), withImage)))
        assertNull(NewsRules.featured(emptyList()))
    }

    @Test fun feedbackChangesTheListAtOnceAsOnAndroid() {
        val base = NewsPage(stories = listOf(s(1, "A"), s(2, "A")))
        assertEquals("read", NewsRules.apply(base, 1, NewsAction.READ).stories.first { it.id == 1L }.state)
        assertEquals("up", NewsRules.apply(base, 2, NewsAction.UP).stories.first { it.id == 2L }.feedback)
        assertEquals(listOf(2L), NewsRules.apply(base, 1, NewsAction.DOWN).stories.map { it.id })
        assertEquals(listOf(1L), NewsRules.apply(base, 2, NewsAction.LESS).stories.map { it.id })
        assertEquals(base, NewsRules.apply(base, 9, NewsAction.UP).copy())
    }

    @Test fun theServerHearsTheSameWordsAsAndroid() {
        assertEquals(listOf("read", "up", "down", "less"), NewsAction.entries.map { it.wire })
    }

    @Test fun onlyMorningAndEveningAreNamedEditions() {
        assertEquals("morning", NewsRules.editionKey("morning"))
        assertEquals("evening", NewsRules.editionKey("evening"))
        assertNull(NewsRules.editionKey("noon"))
    }

    @Test fun theImageCacheForgetsTheLeastRecentlyUsed() {
        val c = Lru<Long, String>(2)
        c.put(1, "a"); c.put(2, "b")
        assertEquals("a", c[1])      // 1 is now the freshest
        c.put(3, "c")                // evicts 2
        assertNull(c[2])
        assertEquals("a", c[1]); assertEquals("c", c[3])
        assertEquals(2, c.size)
        c.clear()
        assertEquals(0, c.size)
    }

    @Test fun aCentreCropKeepsTheTargetsAspect() {
        assertEquals(CropRect(500, 0, 1000, 1000), centreCrop(2000, 1000, 192, 192))   // landscape into a square: the middle
        assertEquals(CropRect(0, 500, 1000, 1000), centreCrop(1000, 2000, 192, 192))   // portrait into a square
        assertEquals(CropRect(0, 0, 640, 320), centreCrop(640, 320, 640, 320))        // already right
        assertEquals(CropRect(0, 200, 800, 400), centreCrop(800, 800, 640, 320))      // a square into 2:1
        assertEquals(CropRect(0, 0, 1, 1), centreCrop(0, 0, 192, 192))                // nothing to crop
    }
}
