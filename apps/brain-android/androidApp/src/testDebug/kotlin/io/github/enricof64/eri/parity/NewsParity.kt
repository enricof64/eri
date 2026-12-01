// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.parity

import io.github.enricof64.eri.brainshell.news.NewsSnapshot
import io.github.enricof64.eri.shared.news.NewsSource
import io.github.enricof64.eri.shared.news.NewsStory
import io.github.enricof64.eri.ui.sections.NewsViewModel

/**
 * The states of ERI News (SPEC 606) on invented data: the usual feed, a section with topics, the empty feed, an empty section («Cultura» has no story), the offline copy,
 * no profile, and the footer of the newsletter (one story, so that it is on screen). The ages are «n hours and a half ago» (the label only changes on the hour), no editions
 * are set (the label of the edition follows the clock), and `updatedAt` is now (the subtitle says «aggiornato ora»), so two runs on the
 * same day draw the same screen.
 */
object NewsFx {
    private fun ago(hours: Int) = (System.currentTimeMillis() / 1000) - hours * 3600L - 1800

    private fun story(id: Long, title: String, section: String, feed: String, hours: Int, topic: String? = null, state: String = "new", sources: Int = 1) =
        NewsStory(
            id = id, title = title, url = "https://news.example/$id", summary = if (id == 1L) "A short summary of the lead story, enough to take two lines of the card on a phone." else "",
            section = section, published = ago(hours), topic = topic, state = state,
            sources = (1..sources).map { NewsSource(feed = if (it == 1) feed else "$feed $it", url = "https://news.example/$id/$it") },
        )

    private fun stories() = listOf(
        story(1, "Central banks hold rates as growth slows", "Economia", "Financial Times", 1, sources = 3),
        story(2, "A new telescope maps the dark corners of the Milky Way", "Scienza", "Nature News", 2),
        story(3, "The city council approves the new bike lanes", "Italia", "Il Corriere", 3, state = "read"),
        story(4, "Open-source chips reach the data centre", "Tecnologia", "Ars Technica", 5, topic = "Chips"),
        story(5, "Why the long commute is shrinking", "Economia", "The Economist", 7),
        story(6, "Local derby ends in a draw", "Sport", "Gazzetta", 9),
        story(7, "Compilers learn to explain their errors", "Tecnologia", "Hacker Dispatch", 12, topic = "Software"),
    )

    private fun snapshot(failed: Boolean = false, conversation: String? = null, list: List<NewsStory> = stories()) = NewsSnapshot(
        profileId = "sample", updatedAt = System.currentTimeMillis(), stories = list,
        sections = listOf("Economia", "Scienza", "Italia", "Tecnologia", "Sport", "Cultura"), prioritySections = listOf("Economia"),
        conversationId = conversation, digestMax = 5, failed = failed,
        subtopics = mapOf("Tecnologia" to listOf("Software", "Chips")),
    )

    fun apply(vm: NewsViewModel, state: String) = when (state) {
        "filter" -> vm.preview(snapshot(), filter = "Tecnologia")
        "empty" -> vm.preview(snapshot(list = emptyList()))
        "empty-filter" -> vm.preview(snapshot(), filter = "Cultura").also { }
        "offline" -> vm.preview(snapshot(failed = true))
        "offline-empty" -> vm.preview(snapshot(failed = true, list = emptyList()))
        "no-profile" -> vm.preview(NewsSnapshot(noProfile = true))
        "newsletter" -> vm.preview(snapshot(conversation = "conv-1", list = stories().take(1)))
        else -> vm.preview(snapshot())
    }
}
