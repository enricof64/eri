// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell.news

import io.github.enricof64.eri.shared.news.NewsEdition
import io.github.enricof64.eri.shared.news.NewsLastEdition
import io.github.enricof64.eri.shared.news.NewsPage
import io.github.enricof64.eri.shared.news.NewsPrefs
import io.github.enricof64.eri.shared.news.NewsStory
import kotlinx.coroutines.CancellationException
import kotlinx.serialization.Serializable
import kotlinx.serialization.builtins.ListSerializer
import kotlinx.serialization.json.Json
import kotlinx.datetime.LocalTime

/**
 * Tiny key-value store (SharedPreferences in the app, a map in tests).
 */
interface NewsKv {
    fun get(key: String): String?
    fun put(key: String, value: String?)
}

/**
 * What a tap does, and its wire value for `/v1/news/items/{id}/feedback`.
 */
enum class NewsAction(val wire: String) {
    READ("read"),
    UP("up"),
    DOWN("down"),
    LESS("less");

    companion object {
        fun fromWire(s: String?): NewsAction? = entries.firstOrNull { it.wire == s }
    }
}

@Serializable
data class NewsSnapshot(
    val profileId: String? = null,
    val updatedAt: Long = 0,                 // epoch ms of the last successful fetch
    val stories: List<NewsStory> = emptyList(),
    val sections: List<String> = emptyList(),
    val prioritySections: List<String> = emptyList(),
    val editions: List<NewsEdition> = emptyList(),
    val conversationId: String? = null,
    val digestMax: Int = 8,                  // stories in one newsletter edition (footer count)
    val failed: Boolean = false,             // last refresh did not reach the server
    val noProfile: Boolean = false,
    val notLinked: Boolean = false,          // server answered 409 news.not_linked or status says not linked
    val subtopics: Map<String, List<String>> = emptyMap(),
    /** The latest newsletter edition (the widget's «La mia newsletter»). */
    val lastEdition: NewsLastEdition? = null,
)

@Serializable
data class PendingNewsAction(val profileId: String, val storyId: Long, val action: String)

/**
 * Where the feed comes from (the active profile's SectionsApi in the app, a fake in tests).
 */
interface NewsRemote {
    fun profileId(): String?
    suspend fun items(): NewsPage
    suspend fun prefs(): NewsPrefs
    suspend fun refresh()

    /**
     * Sends one action; returns normally when done or when the story is gone (404);
     * throws on network/server errors.
     */
    suspend fun feedback(storyId: Long, action: String)

    /**
     * Sets the subtopics configuration for a section.
     */
    suspend fun setSubtopics(subtopics: Map<String, List<String>>): NewsPrefs
}

object NewsView {
    /**
     * Apply action to a story: READ → state="read", UP → feedback="up", DOWN/LESS → removed.
     */
    fun applyAction(stories: List<NewsStory>, id: Long, action: NewsAction): List<NewsStory> =
        when (action) {
            NewsAction.READ -> stories.map { if (it.id == id) it.copy(state = "read") else it }
            NewsAction.UP -> stories.map { if (it.id == id) it.copy(feedback = "up") else it }
            NewsAction.DOWN, NewsAction.LESS -> stories.filter { it.id != id }
        }

    /**
     * Stories to show: drops low and hidden, keeps only section==filter when filter != null.
     */
    fun visible(s: NewsSnapshot, filter: String?): List<NewsStory> {
        val all = s.stories.filter { !it.low && it.state != "hidden" }
        return if (filter == null) all else all.filter { it.section.equals(filter, ignoreCase = true) }
    }

    /**
     * Top N stories: unread first, then read, within each group in server order.
     */
    fun top(s: NewsSnapshot, filter: String?, n: Int = 3): List<NewsStory> {
        val vis = visible(s, filter)
        val unread = vis.filter { it.state != "read" }
        val read = vis.filter { it.state == "read" }
        return (unread + read).take(n)
    }

    /**
     * Group stories by section.
     */
    data class NewsGroup(val section: String, val stories: List<NewsStory>)

    /**
     * Grouped visible stories: sections in order (prioritySections first, then sections order, then first-appearance).
     * Empty groups omitted, blank sections renamed to "Altro".
     */
    fun grouped(s: NewsSnapshot, filter: String?): List<NewsGroup> {
        val vis = visible(s, filter)
        if (vis.isEmpty()) return emptyList()

        val bySection = vis.groupBy { it.section.ifBlank { "Altro" } }
        val order = (s.prioritySections + s.sections).map { it.ifBlank { "Altro" } }.distinct()
        val unordered = bySection.keys.filter { it !in order }
        val sectionOrder = order.filter { it in bySection.keys } + unordered

        return sectionOrder.mapNotNull { section -> bySection[section]?.let { NewsGroup(section, it) } }
    }

    /**
     * Filter choices: every configured section (prioritySections + sections) non-blank, distinct case-insensitively,
     * followed by any section present in visible stories (blank → "Altro") not already listed.
     */
    fun filterChoices(s: NewsSnapshot): List<String> {
        val configured = (s.prioritySections + s.sections)
            .filter { it.isNotBlank() }
            .distinctBy { it.lowercase() }
        val byLower = configured.associateBy { it.lowercase() }
        val configuredList = byLower.values.toList()

        // Add sections from visible stories not already listed
        val vis = visible(s, null)
        val visibleSections = vis.map { if (it.section.isBlank()) "Altro" else it.section }
            .distinct()
            .filter { it.lowercase() !in byLower }

        return configuredList + visibleSections
    }

    /**
     * Next filter in the cycle null → choices[0] → … → last → null.
     * If current not in choices → null; empty choices → null.
     */
    fun nextFilter(current: String?, choices: List<String>): String? {
        if (choices.isEmpty()) return null
        if (current == null) return choices.firstOrNull()
        val idx = choices.indexOf(current)
        return if (idx < 0) null else if (idx + 1 < choices.size) choices[idx + 1] else null
    }

    /**
     * Latest enabled edition whose time <= now; if none passed today, the last one (yesterday's); null if none enabled.
     */
    fun edition(editions: List<NewsEdition>, now: LocalTime): String? {
        val enabled = editions.filter { it.enabled }
        if (enabled.isEmpty()) return null

        val parsed = enabled.mapNotNull { edition -> parseHm(edition.time)?.let { edition.key to it } }
            .sortedBy { it.second }

        val pastToday = parsed.filter { it.second <= now }
        return pastToday.lastOrNull()?.first ?: parsed.lastOrNull()?.first
    }

    private const val NANOS_PER_MINUTE = 60_000_000_000L

    /** «HH:mm» (two digits each, as the server writes it); null when it is anything else. */
    private fun parseHm(t: String): LocalTime? {
        if (t.length != 5 || t[2] != ':') return null
        val h = t.substring(0, 2).takeIf { x -> x.all { it in '0'..'9' } }?.toInt() ?: return null
        val m = t.substring(3, 5).takeIf { x -> x.all { it in '0'..'9' } }?.toInt() ?: return null
        return if (h in 0..23 && m in 0..59) LocalTime(h, m) else null
    }

    /**
     * Minutes from now until today's time+plusMinutes (if past → tomorrow's); null if unparseable; always >= 1.
     */
    fun minutesUntil(time: String, now: LocalTime, plusMinutes: Long = 10): Long? {
        val target = parseHm(time) ?: return null
        val day = 24L * 60 * NANOS_PER_MINUTE
        val deadline = (target.toNanosecondOfDay() + plusMinutes * NANOS_PER_MINUTE).mod(day)
        val mins = (deadline - now.toNanosecondOfDay()) / NANOS_PER_MINUTE
        return if (mins > 0) mins else mins + 24 * 60
    }

    /** How long ago, in the unit a sentence needs; the words are the screen's (resources) or the widget's. */
    sealed interface Age {
        data object Now : Age
        data class Minutes(val n: Long) : Age
        data class Hours(val n: Long) : Age
        data object Yesterday : Age
        data class Days(val n: Long) : Age
    }

    /**
     * Time since [publishedSec] (epoch seconds): null for null/0/the future; under a minute Now, under an hour Minutes, under a day
     * Hours, under two days Yesterday ([yesterday] = false: Days from 24 h on, as the «updated» line says it), else Days.
     */
    fun age(publishedSec: Long?, nowMs: Long, yesterday: Boolean = true): Age? {
        if (publishedSec == null || publishedSec == 0L) return null
        return ageOfMs(nowMs - publishedSec * 1000, yesterday)
    }

    /** [age] of a span in milliseconds; null when negative. */
    fun ageOfMs(ageMs: Long, yesterday: Boolean = true): Age? {
        if (ageMs < 0) return null
        val mins = ageMs / 60_000
        return when {
            mins < 1 -> Age.Now
            mins < 60 -> Age.Minutes(mins)
            mins < 24 * 60 -> Age.Hours(mins / 60)
            yesterday && mins < 48 * 60 -> Age.Yesterday
            else -> Age.Days(mins / (24 * 60))
        }
    }

    /**
     * First non-blank feed name, plus " +N" when more sources; "" if none.
     */
    fun source(story: NewsStory): String {
        val feeds = story.sources.mapNotNull { it.feed.takeIf { f -> f.isNotBlank() } }.distinct()
        return when {
            feeds.isEmpty() -> ""
            feeds.size == 1 -> feeds[0]
            else -> "${feeds[0]} +${feeds.size - 1}"
        }
    }

    /**
     * True iff the URL starts with http:// or https://.
     */
    fun isWebUrl(url: String): Boolean = url.startsWith("http://") || url.startsWith("https://")

    /**
     * Topics configured for a section (case-insensitive key lookup); null section → empty.
     */
    fun topicsOf(s: NewsSnapshot, section: String?): List<String> {
        if (section == null) return emptyList()
        val lower = section.lowercase()
        return s.subtopics.entries.firstOrNull { it.key.lowercase() == lower }?.value.orEmpty()
    }

    /**
     * Groups stories by configured topic with rest group at the end.
     * One group per configured topic having ≥1 story (story.topic equalsIgnoreCase),
     * in configured order, then TopicGroup(null, rest) if rest non-empty.
     * If no topic group has stories: a single TopicGroup(null, stories) (or empty list when stories empty).
     */
    data class TopicGroup(val topic: String?, val stories: List<NewsStory>)

    fun topicGroups(stories: List<NewsStory>, topics: List<String>): List<TopicGroup> {
        if (stories.isEmpty()) return emptyList()

        val lower = topics.map { it.lowercase() }
        val groups = mutableListOf<TopicGroup>()
        val used = mutableSetOf<Long>()

        // Add groups for each configured topic
        for ((idx, topic) in topics.withIndex()) {
            val group = stories.filter { it.topic?.lowercase() == lower[idx] }
            if (group.isNotEmpty()) {
                groups.add(TopicGroup(topic, group))
                used.addAll(group.map { it.id })
            }
        }

        // Add rest group if there are remaining stories
        val rest = stories.filter { it.id !in used }
        if (rest.isNotEmpty()) {
            groups.add(TopicGroup(null, rest))
        }

        // If no topic groups: single group with all stories
        if (groups.isEmpty()) {
            return listOf(TopicGroup(null, stories))
        }

        return groups
    }
}

class NewsFeedRepository(
    private val remote: NewsRemote,
    private val kv: NewsKv,
    private val now: () -> Long = { kotlin.time.Clock.System.now().toEpochMilliseconds() },
) {
    private val json = Json { ignoreUnknownKeys = true; encodeDefaults = true }

    fun cached(): NewsSnapshot? {
        val s = kv.get(KEY)?.let { runCatching { json.decodeFromString(NewsSnapshot.serializer(), it) }.getOrNull() }
        return s?.takeIf { it.profileId == remote.profileId() }
    }

    /**
     * Fresh data: the cache when fresh (not failed, age < FRESH_MS), else server.
     * On error: return cached (or empty with failed=true), rethrow CancellationException.
     */
    suspend fun load(force: Boolean = false, refreshServer: Boolean = false): NewsSnapshot {
        val pid = remote.profileId() ?: return NewsSnapshot(noProfile = true).also { kv.put(KEY, null) }
        val c = cached()
        val t = now()

        if (!force && !refreshServer && c != null && !c.failed && t - c.updatedAt < FRESH_MS) {
            return c
        }

        return try {
            flushPending()
            if (refreshServer) {
                runCatching { remote.refresh() }
                    .onFailure { if (it is CancellationException) throw it }
            }

            val page = remote.items()
            val prefs = try {
                remote.prefs()
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
                // Reuse cached sections/editions/conversationId/subtopics
                NewsPrefs(
                    enabled = true,
                    sections = c?.sections.orEmpty(),
                    prioritySections = c?.prioritySections.orEmpty(),
                    editions = c?.editions.orEmpty(),
                    conversationId = c?.conversationId,
                    digestMax = c?.digestMax ?: 8,
                    subtopics = c?.subtopics.orEmpty(),
                    lastEdition = c?.lastEdition,
                )
            }

            // Re-apply pending actions to the fetched stories
            val pending = pending()
            val stories = pending.fold(page.stories) { acc, p ->
                NewsView.applyAction(acc, p.storyId, NewsAction.fromWire(p.action) ?: return@fold acc)
            }
            val result = NewsSnapshot(
                profileId = pid,
                stories = stories,
                sections = prefs.sections,
                prioritySections = prefs.prioritySections,
                editions = prefs.editions,
                conversationId = prefs.conversationId,
                digestMax = prefs.digestMax,
                updatedAt = t,
                failed = false,
                subtopics = prefs.subtopics,
                lastEdition = prefs.lastEdition,
            )
            kv.put(KEY, json.encodeToString(NewsSnapshot.serializer(), result))
            result
        } catch (e: CancellationException) {
            throw e
        } catch (_: Exception) {
            val fallback = cached() ?: NewsSnapshot(profileId = pid)
            fallback.copy(failed = true)
        }
    }

    /**
     * Optimistically update the cache with an action.
     */
    /** Optimistic: the cache changes at once, the action is queued for [flushPending]. */
    fun apply(storyId: Long, action: NewsAction): NewsSnapshot? {
        val pid = remote.profileId() ?: return null
        // queued even without a cache: the server must still hear about it
        val updated = cached()?.let { c -> c.copy(stories = NewsView.applyAction(c.stories, storyId, action)) }
        updated?.let { kv.put(KEY, json.encodeToString(NewsSnapshot.serializer(), it)) }

        val pending = pending().toMutableList()
        pending.removeAll { it.storyId == storyId && it.action == action.wire }
        pending.add(PendingNewsAction(pid, storyId, action.wire))
        kv.put(PENDING, json.encodeToString(ListSerializer(PendingNewsAction.serializer()), pending.takeLast(MAX_PENDING)))
        return updated
    }

    fun pending(): List<PendingNewsAction> {
        val s = kv.get(PENDING)?.let { runCatching { json.decodeFromString(ListSerializer(PendingNewsAction.serializer()), it) }.getOrNull() }
        return s.orEmpty().filter { it.profileId == remote.profileId() }
    }

    /**
     * Send pending actions in order, remove on success, stop on first error.
     * Rethrow CancellationException.
     */
    suspend fun flushPending(): Int {
        val pid = remote.profileId() ?: return 0
        val actions = pending()
        var remaining = actions
        for (action in actions) {
            try {
                remote.feedback(action.storyId, action.action)
                remaining = remaining.filter { it != action }
                kv.put(PENDING, json.encodeToString(ListSerializer(PendingNewsAction.serializer()), remaining))
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
                break
            }
        }
        return remaining.size
    }

    fun filter(): String? = kv.get(FILTER)

    fun setFilter(section: String?) {
        kv.put(FILTER, section)
    }

    /**
     * Save subtopics for a section: builds the new map from cached subtopics (replacing that section's entry
     * case-insensitively; empty topics → entry removed; topics trimmed, blank dropped, case-insensitive dedupe),
     * calls remote.setSubtopics(map), stores the snapshot, and returns it.
     * Rethrows exceptions (caller shows an error).
     */
    suspend fun saveSubtopics(section: String, topics: List<String>): NewsSnapshot? {
        val pid = remote.profileId() ?: return null
        val current = cached()?.subtopics.orEmpty().toMutableMap()

        // Find and remove the old entry (case-insensitive)
        val oldKey = current.keys.firstOrNull { it.lowercase() == section.lowercase() }
        if (oldKey != null) current.remove(oldKey)

        // Add the new entry if topics is non-empty
        val cleaned = topics
            .map { it.trim() }
            .filter { it.isNotBlank() }
            .distinctBy { it.lowercase() }
        if (cleaned.isNotEmpty()) {
            current[section] = cleaned
        }

        // Call the API
        val prefs = remote.setSubtopics(current)

        // Update and return the snapshot
        val updated = cached()?.copy(subtopics = prefs.subtopics)
        updated?.let { kv.put(KEY, json.encodeToString(NewsSnapshot.serializer(), it)) }
        return updated
    }

    companion object {
        const val KEY = "news.snapshot"
        const val PENDING = "news.pending"
        const val FILTER = "news.filter"
        const val FRESH_MS = 10L * 60 * 1000
        const val MAX_PENDING = 200
    }
}
