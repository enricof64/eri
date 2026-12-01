// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.notes

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

/**
 * A deleted note in Nextcloud's own trash bin (SPEC §74.5): [id] is the trash
 * bin entry (`<file>.d<time>`), not the note id. Times are epoch seconds.
 */
@Serializable
data class TrashedNote(
    val id: String,
    val title: String = "",
    val category: String = "",
    @SerialName("deleted_at") val deletedAt: Double? = null,
    @SerialName("purge_after") val purgeAfter: Double? = null,
)

/** `GET /v1/notes/trash`: [available] false = the Nextcloud has no trash bin. */
@Serializable
data class NotesTrash(
    val available: Boolean = true,
    @SerialName("retention_days") val retentionDays: Int = 30,
    val items: List<TrashedNote> = emptyList(),
)
