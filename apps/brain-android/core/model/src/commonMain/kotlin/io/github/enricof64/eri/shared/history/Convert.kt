// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.history

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

/** «Rendi progetto» (SPEC §98.4): `POST /v1/history/projects/{id}/convert`. */
@Serializable
data class ConvertRequest(
    @SerialName("target_space_id") val targetSpaceId: String,
    @SerialName("dry_run") val dryRun: Boolean = true,
    @SerialName("share_chats") val shareChats: Boolean = false,
    @SerialName("plan_id") val planId: String? = null,
)

@Serializable
data class ConvertResult(
    @SerialName("dry_run") val dryRun: Boolean = true,
    @SerialName("creates_project") val createsProject: Boolean = false,
    val counts: Map<String, Int?> = emptyMap(),
    val blockers: Map<String, Int> = emptyMap(),
    @SerialName("plan_id") val planId: String? = null,
    val converted: Boolean = false,
    @SerialName("folder_id") val folderId: String? = null,
    @SerialName("space_id") val spaceId: String? = null,
    @SerialName("brain_project_id") val brainProjectId: String? = null,
) {
    /** Chats that would move (or moved). */
    val chats: Int get() = counts["chats"] ?: 0
}

/** «Unisci a un progetto» (SPEC §98.X): `POST /v1/history/projects/{id}/merge`. */
@Serializable
data class MergeRequest(
    @SerialName("target_space_id") val targetSpaceId: String,
    @SerialName("target_project_id") val targetProjectId: String,
    @SerialName("dry_run") val dryRun: Boolean = true,
    @SerialName("share_chats") val shareChats: Boolean = false,
    @SerialName("plan_id") val planId: String? = null,
)

@Serializable
data class MergeLink(
    val kind: String = "",
    val ref: String = "",
)

@Serializable
data class MergeSkipped(
    val provider: String = "",
    val path: String = "",
    val reason: String = "",
)

@Serializable
data class MergeAdds(
    val instructions: Boolean = false,
    val links: List<MergeLink> = emptyList(),
    val skipped: List<MergeSkipped> = emptyList(),
)

@Serializable
data class MergeResult(
    @SerialName("dry_run") val dryRun: Boolean = true,
    val folder: Map<String, String> = emptyMap(),
    val target: Map<String, String> = emptyMap(),
    val project: Map<String, String> = emptyMap(),
    @SerialName("chat_folder_id") val chatFolderId: String? = null,
    val counts: Map<String, Int> = emptyMap(),
    val blockers: Map<String, Int> = emptyMap(),
    val adds: MergeAdds = MergeAdds(),
    val options: Map<String, Boolean> = emptyMap(),
    @SerialName("plan_id") val planId: String? = null,
    val merged: Boolean = false,
    @SerialName("folder_id") val folderId: String? = null,
    @SerialName("space_id") val spaceId: String? = null,
    @SerialName("brain_project_id") val brainProjectId: String? = null,
    @SerialName("archived_folder_id") val archivedFolderId: String? = null,
) {
    /** Chats that would move (or moved). */
    val chats: Int get() = counts["chats"] ?: 0
}
