// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.news

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

/** News source information */
@Serializable
data class NewsSource(
    val feed: String = "",
    val url: String = "",
    @SerialName("item_id")
    val itemId: String = "",
)

/** A single news story */
@Serializable
data class NewsStory(
    val id: Long = 0,
    val title: String = "",
    val url: String = "",
    val summary: String = "",
    val why: String = "",
    val section: String = "",
    val score: Int = 0,
    val rank: Double = 0.0,
    val published: Long? = null,
    val sources: List<NewsSource> = emptyList(),
    val state: String = "new",
    val feedback: String? = null,
    val priority: Boolean = false,
    val low: Boolean = false,
    val image: String? = null,
    @SerialName("image_url")
    val imageUrl: String? = null,
    val topic: String? = null,
)

/** News page response with grouped stories */
@Serializable
data class NewsPage(
    val sections: List<String> = emptyList(),
    @SerialName("priority_sections")
    val prioritySections: List<String> = emptyList(),
    val stories: List<NewsStory> = emptyList(),
    @SerialName("low_count")
    val lowCount: Int = 0,
    @SerialName("hidden_count")
    val hiddenCount: Int = 0,
    val subtopics: Map<String, List<String>> = emptyMap(),
)

/** News status (linked, enabled, etc.) */
@Serializable
data class NewsStatus(
    val linked: Boolean = false,
    val enabled: Boolean = false,
    @SerialName("last_poll")
    val lastPoll: Long? = null,
    @SerialName("last_error")
    val lastError: String? = null,
    val counts: NewsCounts = NewsCounts(),
)

/** Counts for news */
@Serializable
data class NewsCounts(
    val stories: Int = 0,
    val visible: Int = 0,
    val unread: Int = 0,
)

/** One newsletter edition of the person's prefs (`key` = morning|evening, `time` = "HH:mm"). */
@Serializable
data class NewsEdition(val key: String = "", val time: String = "", val enabled: Boolean = true)

/** `GET /v1/news/prefs` (only what the app reads; unknown keys ignored). */
@Serializable
data class NewsPrefs(
    val enabled: Boolean = false,
    val sections: List<String> = emptyList(),
    @SerialName("priority_sections") val prioritySections: List<String> = emptyList(),
    val editions: List<NewsEdition> = emptyList(),
    /** Stories in one newsletter edition (3..15). */
    @SerialName("digest_max") val digestMax: Int = 8,
    /** The «ERI News» conversation holding the newsletters (null until the first one). */
    @SerialName("conversation_id") val conversationId: String? = null,
    val subtopics: Map<String, List<String>> = emptyMap(),
    /** The latest edition sent (SPEC §177: the widget's «La mia newsletter»); null until one is sent. */
    @SerialName("last_edition") val lastEdition: NewsLastEdition? = null,
)

/** The latest newsletter edition: its title, «Il punto» lines and the conversation holding it. */
@Serializable
data class NewsLastEdition(
    val date: String = "",
    val edition: String = "",
    val title: String = "",
    val points: List<String> = emptyList(),
    val stories: Int = 0,
    @SerialName("conversation_id") val conversationId: String? = null,
)

/** `POST /v1/news/items/{id}/feedback` answer. */
@Serializable
data class NewsFeedbackResult(
    val story: NewsStory? = null,
    @SerialName("freshrss_synced") val freshrssSynced: Boolean? = null,
)

/** `POST /v1/news/refresh` answer. `pending` = items left for the next poll. */
@Serializable
data class NewsRefreshResult(
    val new: Int = 0,
    val classified: Int = 0,
    val pending: Int = 0,
    @SerialName("read_synced") val readSynced: Int = 0,
)

/** Request body for `PUT /v1/news/prefs` with subtopics. */
@Serializable
data class NewsSubtopicsUpdate(val subtopics: Map<String, List<String>>)
