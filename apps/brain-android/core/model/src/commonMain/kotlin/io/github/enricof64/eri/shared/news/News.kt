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
