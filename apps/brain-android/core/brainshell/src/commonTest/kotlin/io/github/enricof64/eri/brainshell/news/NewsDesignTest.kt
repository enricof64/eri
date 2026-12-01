// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell.news

import io.github.enricof64.eri.shared.news.NewsEdition
import io.github.enricof64.eri.shared.news.NewsSource
import io.github.enricof64.eri.shared.news.NewsStory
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
    fun badgeInitials() {
        assertEquals("FT", NewsDesign.badge("Financial Times"))
        assertEquals("AN", NewsDesign.badge("ANSA"))
        assertEquals("IP", NewsDesign.badge("Il Post"))
        assertEquals("", NewsDesign.badge(" "))
    }

    @Test
    fun sectionToneIsStableAndInRange() {
        assertEquals(NewsDesign.sectionTone("Tech"), NewsDesign.sectionTone("tech"))
        listOf("", "World", "Tech", "Economia", "Sport").forEach {
            assertTrue(NewsDesign.sectionTone(it) in 0..3)
        }
    }

    @Test
    fun topicLabelsAllNullWhenFilterIsNull() {
        val stories = listOf(story(1, "World"), story(2, "World"))
        val labels = NewsDesign.topicLabels(snap, null, stories)
        assertEquals(listOf(null, null), labels)
    }

    @Test
    fun topicLabelsAllNullWhenNoTopics() {
        val stories = listOf(story(1, "World"), story(2, "World"))
        val labels = NewsDesign.topicLabels(snap, "World", stories)
        assertEquals(listOf(null, null), labels)
    }

    @Test
    fun topicLabelsShowsTopicAndRest() {
        val snapWithTopics = snap.copy(subtopics = mapOf("Tech" to listOf("AI", "Security")))
        val stories = listOf(
            story(1, "Tech").copy(topic = "AI"),
            story(2, "Tech").copy(topic = "AI"),
            story(3, "Tech").copy(topic = "Security"),
            story(4, "Tech"),
        )
        val labels = NewsDesign.topicLabels(snapWithTopics, "Tech", stories)
        assertEquals(listOf(NewsDesign.TopicLabel("AI"), null, NewsDesign.TopicLabel("Security"), NewsDesign.TopicLabel(null)), labels)
    }

    @Test
    fun pageReordersUnderFilterWithTopics() {
        val snapWithTopics = snap.copy(
            subtopics = mapOf("Tech" to listOf("AI", "Security")),
            stories = snap.stories + listOf(
                story(5, "Tech").copy(topic = "AI"),
                story(6, "Tech").copy(topic = "Security"),
            ),
        )
        val p = NewsDesign.page(snapWithTopics, "Tech")
        assertEquals(5L, p.featured?.id)
        assertEquals(listOf(6L, 3L, 4L), p.rest.map { it.id })
        // «Per te» keeps the server order
        assertEquals(listOf(2L, 3L, 4L, 5L, 6L), NewsDesign.page(snapWithTopics, null).rest.map { it.id })
    }
}
