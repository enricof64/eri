package io.github.enricof64.eri.news

import io.github.enricof64.eri.shared.news.NewsEdition
import io.github.enricof64.eri.shared.news.NewsPage
import io.github.enricof64.eri.shared.news.NewsPrefs
import io.github.enricof64.eri.shared.news.NewsSource
import io.github.enricof64.eri.shared.news.NewsStory
import java.time.LocalTime
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue
import kotlinx.coroutines.test.runTest

class NewsFeedTest {
    private class MapKv : NewsKv {
        private val store = mutableMapOf<String, String>()

        override fun get(key: String): String? = store[key]
        override fun put(key: String, value: String?) {
            if (value == null) store.remove(key) else store[key] = value
        }
    }

    private class FakeRemote : NewsRemote {
        var currentProfileId: String? = null
        var itemsResult: NewsPage = NewsPage()
        var prefsResult: NewsPrefs = NewsPrefs(enabled = true, sections = emptyList(), prioritySections = emptyList())
        var refreshCalled = false
        var feedbackCalls = mutableListOf<Pair<Long, String>>()
        var shouldThrow: Exception? = null
        var feedbackThrow: Exception? = null
        var itemsCallCount = 0
        var setSubtopicsCall: Map<String, List<String>>? = null

        override fun profileId(): String? = currentProfileId

        override suspend fun items(): NewsPage {
            itemsCallCount++
            shouldThrow?.let { throw it }
            return itemsResult
        }

        override suspend fun prefs(): NewsPrefs {
            shouldThrow?.let { throw it }
            return prefsResult
        }

        override suspend fun refresh() {
            shouldThrow?.let { throw it }
            refreshCalled = true
        }

        override suspend fun feedback(storyId: Long, action: String) {
            feedbackThrow?.let { throw it }
            feedbackCalls.add(storyId to action)
        }

        override suspend fun setSubtopics(subtopics: Map<String, List<String>>): io.github.enricof64.eri.shared.news.NewsPrefs {
            setSubtopicsCall = subtopics
            return prefsResult.copy(subtopics = subtopics)
        }
    }

    private fun story(
        id: Long = 1L,
        title: String = "Story one",
        section: String = "Tech",
        feed: String = "Example Feed",
        state: String = "new",
    ): NewsStory =
        NewsStory(
            id = id,
            title = title,
            url = "https://news.example.com/$id",
            summary = "Summary",
            why = "Why",
            section = section,
            score = 10,
            rank = 0.5,
            published = 1000L,
            sources = listOf(NewsSource(feed = feed, url = "https://feed.example.com/$id")),
            state = state,
        )

    @Test
    fun layoutForSize() {
        assertEquals(NewsLayout.SMALL, NewsLayout.forSize(110f, 110f))
        assertEquals(NewsLayout.SMALL, NewsLayout.forSize(250f, 179f))
        assertEquals(NewsLayout.MEDIUM, NewsLayout.forSize(250f, 180f))
        assertEquals(NewsLayout.SMALL, NewsLayout.forSize(249f, 600f))
        assertEquals(NewsLayout.MEDIUM, NewsLayout.forSize(250f, 299f))
        assertEquals(NewsLayout.LARGE, NewsLayout.forSize(250f, 300f))
        assertEquals(NewsLayout.LARGE, NewsLayout.forSize(411f, 700f))
    }

    @Test
    fun actionMapping() {
        assertEquals(NewsAction.READ, NewsAction.fromWire("read"))
        assertEquals(NewsAction.UP, NewsAction.fromWire("up"))
        assertEquals(NewsAction.DOWN, NewsAction.fromWire("down"))
        assertEquals(NewsAction.LESS, NewsAction.fromWire("less"))
        assertNull(NewsAction.fromWire("unknown"))
        assertNull(NewsAction.fromWire(null))
    }

    @Test
    fun applyActionRead() {
        val stories = listOf(story(1), story(2))
        val updated = NewsView.applyAction(stories, 1, NewsAction.READ)
        assertEquals("read", updated[0].state)
        assertEquals("new", updated[1].state)
    }

    @Test
    fun applyActionUp() {
        val stories = listOf(story(1))
        val updated = NewsView.applyAction(stories, 1, NewsAction.UP)
        assertEquals("up", updated[0].feedback)
    }

    @Test
    fun applyActionDownAndLess() {
        val stories = listOf(story(1), story(2), story(3))
        val updated = NewsView.applyAction(stories, 2, NewsAction.DOWN)
        assertEquals(2, updated.size)
        assertEquals(1L, updated[0].id)
        assertEquals(3L, updated[1].id)

        val updated2 = NewsView.applyAction(stories, 2, NewsAction.LESS)
        assertEquals(2, updated2.size)
    }

    @Test
    fun tapMarksReadAndFlushPending() = runTest {
        val fake = FakeRemote()
        fake.currentProfileId = "profile1"
        fake.itemsResult = NewsPage(sections = listOf("Tech"), stories = listOf(story(1), story(2)))
        val repo = NewsFeedRepository(fake, MapKv())

        repo.load()
        val snapshot = repo.apply(1, NewsAction.READ)
        assertEquals("read", snapshot?.stories?.find { it.id == 1L }?.state)
        assertEquals(1, repo.pending().size)

        repo.flushPending()
        assertEquals(1, fake.feedbackCalls.size)
        assertEquals(1L to "read", fake.feedbackCalls[0])
        assertEquals(0, repo.pending().size)
    }

    @Test
    fun pendingKeptOnNetworkErrorAndRetried() = runTest {
        val fake = FakeRemote()
        fake.currentProfileId = "profile1"
        fake.itemsResult = NewsPage(sections = listOf("Tech"), stories = listOf(story(1)))
        val repo = NewsFeedRepository(fake, MapKv())

        repo.load()
        repo.apply(1, NewsAction.UP)
        assertEquals(1, repo.pending().size)

        fake.feedbackThrow = Exception("Network error")
        assertEquals(1, repo.flushPending())

        fake.feedbackThrow = null
        assertEquals(0, repo.flushPending())
        assertEquals(1, fake.feedbackCalls.size)
    }

    @Test
    fun unsyncedReadStaysReadAfterReload() = runTest {
        val fake = FakeRemote()
        fake.currentProfileId = "profile1"
        fake.itemsResult = NewsPage(sections = listOf("Tech"), stories = listOf(story(1, state = "new")))
        val repo = NewsFeedRepository(fake, MapKv())

        repo.load()
        repo.apply(1, NewsAction.READ)
        fake.feedbackThrow = Exception("Network error")
        repo.flushPending()

        val reloaded = repo.load(force = true)
        assertEquals("read", reloaded.stories[0].state)
    }

    @Test
    fun offlineReturnsCachedWithFailedFlag() = runTest {
        val fake = FakeRemote()
        fake.currentProfileId = "profile1"
        fake.itemsResult = NewsPage(sections = listOf("Tech"), stories = listOf(story(1)))
        val repo = NewsFeedRepository(fake, MapKv())

        repo.load()
        fake.shouldThrow = Exception("Network error")
        val result = repo.load(force = true)
        assertTrue(result.failed)
        assertEquals(1, result.stories.size)
    }

    @Test
    fun profileIsolation() = runTest {
        val fake = FakeRemote()
        fake.currentProfileId = "a"
        fake.itemsResult = NewsPage(sections = listOf("Tech"), stories = listOf(story(1)))
        val repo = NewsFeedRepository(fake, MapKv())

        repo.load()
        fake.currentProfileId = "b"
        assertNull(repo.cached())
    }

    @Test
    fun freshCache() = runTest {
        val fake = FakeRemote()
        fake.currentProfileId = "profile1"
        fake.itemsResult = NewsPage(sections = listOf("Tech"), stories = listOf(story(1)))
        val repo = NewsFeedRepository(fake, MapKv())

        repo.load()
        assertEquals(1, fake.itemsCallCount)
        repo.load()
        assertEquals(1, fake.itemsCallCount) // Not called again
    }

    @Test
    fun groupingOrder() {
        val s = NewsSnapshot(
            sections = listOf("Tech", "World", "Sport"),
            prioritySections = listOf("World"),
            stories = listOf(
                story(1, section = "Tech"),
                story(2, section = "World"),
                story(3, section = "Sport"),
                story(4, section = ""),
            ),
        )
        val groups = NewsView.grouped(s, null)
        assertEquals(4, groups.size)
        assertEquals("World", groups[0].section)
        assertEquals("Tech", groups[1].section)
        assertEquals("Sport", groups[2].section)
        assertEquals("Altro", groups[3].section)
    }

    @Test
    fun filterKeepsOnlySection() {
        val s = NewsSnapshot(
            sections = listOf("Tech", "World"),
            stories = listOf(
                story(1, section = "Tech"),
                story(2, section = "World"),
                story(3, section = "Tech"),
            ),
        )
        val vis = NewsView.visible(s, "tech")
        assertEquals(2, vis.size)
        assertTrue(vis.all { it.section.equals("Tech", ignoreCase = true) })
    }

    @Test
    fun topWithUnreadFirst() {
        val s = NewsSnapshot(
            sections = listOf("Tech"),
            stories = listOf(
                story(1, state = "read"),
                story(2, state = "new"),
                story(3, state = "new"),
                story(4, state = "read"),
            ),
        )
        val top = NewsView.top(s, null, 3)
        assertEquals(3, top.size)
        assertEquals(2L, top[0].id)
        assertEquals(3L, top[1].id)
        assertEquals(1L, top[2].id)
    }

    @Test
    fun nextFilterCycleAndUnknown() {
        val choices = listOf("Tech", "World", "Sport")
        assertEquals("Tech", NewsView.nextFilter(null, choices))
        assertEquals("World", NewsView.nextFilter("Tech", choices))
        assertEquals("Sport", NewsView.nextFilter("World", choices))
        assertNull(NewsView.nextFilter("Sport", choices))
        assertNull(NewsView.nextFilter("unknown", choices))
        assertNull(NewsView.nextFilter(null, emptyList()))
    }

    @Test
    fun editionSelection() {
        val editions = listOf(
            NewsEdition(key = "morning", time = "07:30", enabled = true),
            NewsEdition(key = "evening", time = "19:00", enabled = true),
        )
        assertEquals("evening", NewsView.edition(editions, LocalTime.parse("06:00")))
        assertEquals("morning", NewsView.edition(editions, LocalTime.parse("08:00")))
        assertEquals("evening", NewsView.edition(editions, LocalTime.parse("20:00")))

        val disabled = listOf(
            NewsEdition(key = "evening", time = "19:00", enabled = false),
            NewsEdition(key = "morning", time = "07:30", enabled = true),
        )
        assertEquals("morning", NewsView.edition(disabled, LocalTime.parse("20:00")))
        assertNull(NewsView.edition(emptyList(), LocalTime.parse("12:00")))
    }

    @Test
    fun editionLabel() {
        assertEquals("Edizione del mattino", NewsView.editionLabel("morning"))
        assertEquals("Edizione della sera", NewsView.editionLabel("evening"))
        assertEquals("ERI News", NewsView.editionLabel("unknown"))
        assertEquals("ERI News", NewsView.editionLabel(null))
    }

    @Test
    fun minutesUntil() {
        assertEquals(40L, NewsView.minutesUntil("07:30", LocalTime.parse("07:00"), 10))
        val after = NewsView.minutesUntil("07:30", LocalTime.parse("08:00"), 10)
        assertTrue((after ?: 0) >= 23 * 60 + 40)
        assertNull(NewsView.minutesUntil("invalid", LocalTime.parse("07:00")))
    }

    @Test
    fun ago() {
        val now = 5000L
        assertEquals("", NewsView.ago(null, now))
        assertEquals("", NewsView.ago(0L, now))
        assertEquals("ora", NewsView.ago(4L, now)) // 1 sec ago
        assertEquals("5 min", NewsView.ago((now - 5 * 60_000) / 1000, now))
        assertEquals("3 h", NewsView.ago((now - 3 * 60 * 60_000) / 1000, now))
        assertEquals("ieri", NewsView.ago((now - 30 * 60 * 60_000) / 1000, now))
        assertEquals("3 g", NewsView.ago((now - 72 * 60 * 60_000) / 1000, now))
    }

    @Test
    fun sourceFromStories() {
        val s1 = story(1).copy(sources = listOf(NewsSource(feed = "Example Feed")))
        assertEquals("Example Feed", NewsView.source(s1))

        val s2 = s1.copy(sources = listOf(NewsSource(feed = "Example Feed"), NewsSource(feed = "Other Feed")))
        assertEquals("Example Feed +1", NewsView.source(s2))

        val s3 = story(1).copy(sources = emptyList())
        assertEquals("", NewsView.source(s3))
    }

    @Test
    fun isWebUrl() {
        assertTrue(NewsView.isWebUrl("https://example.com"))
        assertTrue(NewsView.isWebUrl("http://example.com"))
        assertFalse(NewsView.isWebUrl("ftp://example.com"))
        assertFalse(NewsView.isWebUrl("example.com"))
    }

    @Test
    fun filterChoicesIncludesConfiguredSectionsAndNewSectionsFromStories() {
        val s = NewsSnapshot(
            sections = listOf("Tech", "World"),
            prioritySections = listOf("World"),
            stories = listOf(
                story(1, section = "Tech"),
                story(2, section = "World"),
                story(3, section = "Sport"),
                story(4, section = ""),
            ),
        )
        val choices = NewsView.filterChoices(s)
        assertEquals(listOf("World", "Tech", "Sport", "Altro"), choices)
    }

    @Test
    fun filterChoicesDedupesCaseInsensitively() {
        val s = NewsSnapshot(
            sections = listOf("Tech", "tech"),
            prioritySections = listOf("TECH"),
            stories = listOf(
                story(1, section = "Tech"),
                story(2, section = "WORLD"),
            ),
        )
        val choices = NewsView.filterChoices(s)
        assertEquals(listOf("TECH", "WORLD"), choices)
    }

    @Test
    fun topicsOf() {
        val s = NewsSnapshot(
            subtopics = mapOf(
                "Tech" to listOf("AI", "Blockchain"),
                "World" to listOf("Europe"),
            ),
        )
        assertEquals(listOf("AI", "Blockchain"), NewsView.topicsOf(s, "Tech"))
        assertEquals(listOf("AI", "Blockchain"), NewsView.topicsOf(s, "tech"))
        assertEquals(listOf("Europe"), NewsView.topicsOf(s, "World"))
        assertEquals(emptyList(), NewsView.topicsOf(s, "Sport"))
        assertEquals(emptyList(), NewsView.topicsOf(s, null))
    }

    @Test
    fun topicGroupsGroupsByConfiguredTopic() {
        val stories = listOf(
            story(1, section = "Tech", state = "new").copy(topic = "AI"),
            story(2, section = "Tech").copy(topic = "Blockchain"),
            story(3, section = "Tech").copy(topic = "AI"),
            story(4, section = "Tech"),
        )
        val topics = listOf("AI", "Blockchain")
        val groups = NewsView.topicGroups(stories, topics)

        assertEquals(3, groups.size)
        assertEquals("AI", groups[0].topic)
        assertEquals(2, groups[0].stories.size)
        assertEquals(listOf(1L, 3L), groups[0].stories.map { it.id })

        assertEquals("Blockchain", groups[1].topic)
        assertEquals(1, groups[1].stories.size)
        assertEquals(2L, groups[1].stories[0].id)

        assertEquals(null, groups[2].topic)
        assertEquals(1, groups[2].stories.size)
        assertEquals(4L, groups[2].stories[0].id)
    }

    @Test
    fun topicGroupsCaseInsensitive() {
        val stories = listOf(
            story(1).copy(topic = "AI"),
            story(2).copy(topic = "ai"),
        )
        val groups = NewsView.topicGroups(stories, listOf("AI"))
        assertEquals(1, groups.size)
        assertEquals("AI", groups[0].topic)
        assertEquals(2, groups[0].stories.size)
    }

    @Test
    fun topicGroupsEmptyWhenNoMatchingTopics() {
        val stories = listOf(
            story(1).copy(topic = "Sport"),
        )
        val groups = NewsView.topicGroups(stories, listOf("AI"))
        assertEquals(1, groups.size)
        assertEquals(null, groups[0].topic)
        assertEquals(1, groups[0].stories.size)
    }

    @Test
    fun topicGroupsEmptyListWhenNoStories() {
        val groups = NewsView.topicGroups(emptyList(), listOf("AI"))
        assertEquals(0, groups.size)
    }

    @Test
    fun saveSubtopicsUpdatesAndSyncs() = runTest {
        val fake = FakeRemote()
        fake.currentProfileId = "profile1"
        fake.itemsResult = NewsPage(sections = listOf("Tech"), stories = listOf(story(1)))
        fake.prefsResult = NewsPrefs(enabled = true, sections = listOf("Tech"), subtopics = mapOf("Tech" to listOf("AI")))
        val repo = NewsFeedRepository(fake, MapKv())

        repo.load()
        val result = repo.saveSubtopics("Tech", listOf("AI", "Blockchain"))

        assertNotNull(result)
        assertEquals(mapOf("Tech" to listOf("AI", "Blockchain")), fake.setSubtopicsCall)
        assertEquals(mapOf("Tech" to listOf("AI", "Blockchain")), result.subtopics)
    }

    @Test
    fun saveSubtopicsRemovesEmptyTopics() = runTest {
        val fake = FakeRemote()
        fake.currentProfileId = "profile1"
        fake.itemsResult = NewsPage(sections = listOf("Tech"), stories = listOf(story(1)))
        fake.prefsResult = NewsPrefs(enabled = true, sections = listOf("Tech"), subtopics = mapOf())
        val repo = NewsFeedRepository(fake, MapKv())

        repo.load()
        repo.saveSubtopics("Tech", emptyList())

        assertEquals(mapOf<String, List<String>>(), fake.setSubtopicsCall)
    }

    @Test
    fun loadCopiesSubtopicsFromPrefs() = runTest {
        val fake = FakeRemote()
        fake.currentProfileId = "profile1"
        fake.itemsResult = NewsPage(sections = listOf("Tech"), stories = listOf(story(1)))
        fake.prefsResult = NewsPrefs(
            enabled = true,
            sections = listOf("Tech"),
            subtopics = mapOf("Tech" to listOf("AI", "ML")),
        )
        val repo = NewsFeedRepository(fake, MapKv())

        val snapshot = repo.load()
        assertEquals(mapOf("Tech" to listOf("AI", "ML")), snapshot.subtopics)
    }
}
