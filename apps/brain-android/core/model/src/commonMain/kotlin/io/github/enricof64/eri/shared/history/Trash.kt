// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.history

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

/**
 * The 30-day trash (SPEC §74): a deleted chat, before the daily purge deletes
 * it for good. Times are epoch seconds, as brain-assist sends them.
 */
@Serializable
data class TrashedConversation(
    val id: String,
    val title: String = "",
    val category: String? = null,
    @SerialName("deleted_at") val deletedAt: Double? = null,
    @SerialName("purge_after") val purgeAfter: Double? = null,
)

/** `GET /v1/history/trash`. */
@Serializable
data class ChatTrashPage(
    @SerialName("retention_days") val retentionDays: Int = 30,
    val results: List<TrashedConversation> = emptyList(),
)

/** Whole days left before the purge (0 = today), or null when unknown. */
fun daysLeft(purgeAfterEpochS: Double?, nowEpochS: Double): Int? {
    if (purgeAfterEpochS == null) return null
    val d = (purgeAfterEpochS - nowEpochS) / 86400.0
    return if (d <= 0) 0 else kotlin.math.ceil(d).toInt()
}
