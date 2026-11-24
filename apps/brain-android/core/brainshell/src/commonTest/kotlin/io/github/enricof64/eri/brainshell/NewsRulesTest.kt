package io.github.enricof64.eri.brainshell

import io.github.enricof64.eri.brainshell.sections.NewsRules
import io.github.enricof64.eri.shared.news.NewsPage
import io.github.enricof64.eri.shared.news.NewsSource
import io.github.enricof64.eri.shared.news.NewsStory
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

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
}
