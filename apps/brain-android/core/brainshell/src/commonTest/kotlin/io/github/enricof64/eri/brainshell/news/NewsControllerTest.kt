// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell.news

import io.github.enricof64.eri.shared.news.NewsPage
import io.github.enricof64.eri.shared.news.NewsPrefs
import io.github.enricof64.eri.shared.news.NewsStory
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** The controller of ERI News (SPEC 606) over a fake server and a map for the phone's preferences. */
@OptIn(kotlinx.coroutines.ExperimentalCoroutinesApi::class)
class NewsControllerTest {
    private class MapKv : NewsKv {
        val store = mutableMapOf<String, String>()
        override fun get(key: String) = store[key]
        override fun put(key: String, value: String?) { if (value == null) store.remove(key) else store[key] = value }
    }

    private class Remote : NewsRemote {
        var profile: String? = "p1"
        var page = NewsPage(stories = listOf(story(1, "Tech"), story(2, "Sport")), sections = listOf("Tech", "Sport"))
        var down = false
        var feedback = mutableListOf<Pair<Long, String>>()
        var subtopicsFail = false
        var refreshes = 0
        override fun profileId() = profile
        override suspend fun items(): NewsPage { if (down) error("offline"); return page }
        override suspend fun prefs() = NewsPrefs(enabled = true, sections = listOf("Tech", "Sport"))
        override suspend fun refresh() { refreshes++ }
        override suspend fun feedback(storyId: Long, action: String) { feedback += storyId to action }
        override suspend fun setSubtopics(subtopics: Map<String, List<String>>): NewsPrefs {
            if (subtopicsFail) error("no")
            return NewsPrefs(enabled = true, subtopics = subtopics)
        }
    }

    private class Spy {
        val loaded = mutableListOf<NewsSnapshot>()
        var changed = 0
        var flushed = 0
        val opened = mutableListOf<String>()
        val hooks = NewsHooks(loaded = { loaded += it }, changed = { changed++ }, flushSoon = { flushed++ }, openUrl = { opened += it })
    }

    private companion object {
        fun story(id: Long, section: String) = NewsStory(id = id, title = "t$id", url = "https://x.org/$id", section = section)
    }

    private fun repo(remote: Remote, kv: MapKv = MapKv()) = NewsFeedRepository(remote, kv, now = { 1_000_000L })

    @Test fun startLoadsOnceAndTellsThePlatform() = runTest {
        val spy = Spy()
        val c = NewsController(repo(Remote()), this, spy.hooks)
        assertTrue(c.start())
        assertFalse(c.start())
        advanceUntilIdle()
        assertEquals(listOf(1L, 2L), c.state.value.snapshot?.stories?.map { it.id })
        assertFalse(c.state.value.refreshing)
        assertEquals(1, spy.loaded.size)
        assertTrue(spy.changed >= 1)
    }

    @Test fun theCachedFeedAndFilterAreShownBeforeTheLoad() = runTest {
        val kv = MapKv()
        val remote = Remote()
        val first = NewsController(repo(remote, kv), this)
        first.start(); advanceUntilIdle(); first.setFilter("Tech")
        val c = NewsController(repo(remote, kv), this)
        assertEquals("Tech", c.state.value.filter)
        assertNotNull(c.state.value.snapshot)
    }

    @Test fun anOfflineForcedLoadKeepsTheCopyAndSaysSo() = runTest {
        val remote = Remote()
        val spy = Spy()
        val c = NewsController(repo(remote), this, spy.hooks)
        c.start(); advanceUntilIdle()
        remote.down = true
        c.load(force = true); advanceUntilIdle()
        assertTrue(c.state.value.snapshot!!.failed)
        assertEquals(2, c.state.value.snapshot!!.stories.size)
        assertEquals(NewsNote.OFFLINE, c.state.value.note)
        assertEquals(1, spy.loaded.size) // a failed load is not "loaded"
        c.noteShown()
        assertNull(c.state.value.note)
    }

    @Test fun noProfileIsNotLoadedEither() = runTest {
        val remote = Remote().apply { profile = null }
        val spy = Spy()
        val c = NewsController(repo(remote), this, spy.hooks)
        c.start(); advanceUntilIdle()
        assertTrue(c.state.value.snapshot!!.noProfile)
        assertTrue(spy.loaded.isEmpty())
    }

    @Test fun refreshFromTheServerAsksTheServerToPollFirst() = runTest {
        val remote = Remote()
        val c = NewsController(repo(remote), this)
        c.load(force = true, refreshServer = true); advanceUntilIdle()
        assertEquals(1, remote.refreshes)
    }

    @Test fun openMarksReadQueuesAndOpensTheAddress() = runTest {
        val remote = Remote()
        val spy = Spy()
        val c = NewsController(repo(remote), this, spy.hooks)
        c.start(); advanceUntilIdle()
        c.open(1, "https://x.org/1")
        assertEquals(listOf("https://x.org/1"), spy.opened)
        assertEquals(1, spy.flushed)
        assertEquals("read", c.state.value.snapshot!!.stories.first { it.id == 1L }.state)
    }

    @Test fun feedbackIsOptimisticAndSaysWhatItDid() = runTest {
        val c = NewsController(repo(Remote()), this)
        c.start(); advanceUntilIdle()
        c.feedback(1, NewsAction.UP)
        assertEquals("up", c.state.value.snapshot!!.stories.first { it.id == 1L }.feedback)
        assertEquals(NewsNote.UP, c.state.value.note)
        c.feedback(2, NewsAction.DOWN)
        assertEquals(listOf(1L), c.state.value.snapshot!!.stories.map { it.id })
        assertEquals(NewsNote.DOWN, c.state.value.note)
        c.feedback(1, NewsAction.LESS)
        assertEquals(NewsNote.LESS, c.state.value.note)
        assertTrue(c.state.value.snapshot!!.stories.isEmpty())
    }

    @Test fun theFilterIsKeptAndRedrawsTheWidgets() = runTest {
        val spy = Spy()
        val kv = MapKv()
        val c = NewsController(repo(Remote(), kv), this, spy.hooks)
        c.setFilter("Sport")
        assertEquals("Sport", c.state.value.filter)
        assertEquals("Sport", kv.store[NewsFeedRepository.FILTER])
        assertEquals(1, spy.changed)
        c.setFilter(null)
        assertNull(c.state.value.filter)
    }

    @Test fun topicsAreSplitOnCommasAndLinesAndSaved() = runTest {
        val remote = Remote()
        val c = NewsController(repo(remote), this)
        c.start(); advanceUntilIdle()
        c.saveTopics("Tech", " Chips, Software\nchips ,, ")
        advanceUntilIdle()
        assertEquals(listOf("Chips", "Software"), c.state.value.snapshot!!.subtopics["Tech"])
    }

    @Test fun aFailedSaveOfTopicsSaysSo() = runTest {
        val remote = Remote()
        val c = NewsController(repo(remote), this)
        c.start(); advanceUntilIdle()
        remote.subtopicsFail = true
        c.saveTopics("Tech", "Chips"); advanceUntilIdle()
        assertEquals(NewsNote.TOPICS_ERROR, c.state.value.note)
    }

    @Test fun resetReadsTheOtherProfilesCache() = runTest {
        val remote = Remote()
        val c = NewsController(repo(remote), this)
        c.start(); advanceUntilIdle()
        remote.profile = "p2"
        c.reset()
        assertNull(c.state.value.snapshot) // p1's copy is not shown to p2
        advanceUntilIdle()
        assertNotNull(c.state.value.snapshot)
    }

    @Test fun previewShowsFixedData() = runTest {
        val c = NewsController(repo(Remote()), this)
        c.preview(NewsSnapshot(stories = listOf(story(9, "A"))), "A")
        assertEquals("A", c.state.value.filter)
        assertEquals(9L, c.state.value.snapshot!!.stories.single().id)
    }
}
