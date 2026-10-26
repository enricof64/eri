package io.github.enricof64.eri.shared.history

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

/** «Trasforma in progetto ERI Work» (SPEC §98.4): `POST /v1/history/projects/{id}/convert`. */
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
