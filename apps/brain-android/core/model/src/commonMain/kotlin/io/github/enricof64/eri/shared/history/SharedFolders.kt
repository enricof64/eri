// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.history

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonPrimitive

// Shared chat folders (SPEC §805): a folder shared with another user of the same
// server, by invitation. Every field the server may omit has a default.

object SharedRoles {
    const val VIEWER = "viewer"
    const val WRITER = "writer"
    const val OWNER = "owner"
    val assignable: List<String> = listOf(WRITER, VIEWER)
}

object SharedStatus {
    const val INVITED = "invited"
    const val ACTIVE = "active"
}

@Serializable
data class SharedMember(
    @SerialName("user_id") val userId: String,
    val name: String = "",
    val role: String = SharedRoles.WRITER,
    val status: String = SharedStatus.ACTIVE,
    @SerialName("invited_by") val invitedBy: String = "",
    @SerialName("invited_at") val invitedAt: Double = 0.0,
    @SerialName("answered_at") val answeredAt: Double? = null,
    /** Set only by a revoke/leave answer: how many chats the member kept a copy of. */
    @SerialName("copied_chats") val copiedChats: Int = 0,
) {
    val pending: Boolean get() = status == SharedStatus.INVITED
    val label: String get() = name.ifBlank { userId }
}

@Serializable
data class SharedOwner(@SerialName("user_id") val userId: String, val name: String = "") {
    val label: String get() = name.ifBlank { userId }
}

@Serializable
data class SharedLimits(@SerialName("max_members") val maxMembers: Int = 5)

/** `GET /v1/history/projects/{id}/shares`: the owner, the caller's role and the members. */
@Serializable
data class FolderShares(
    val owner: SharedOwner,
    val role: String? = null,
    val members: List<SharedMember> = emptyList(),
    val limits: SharedLimits = SharedLimits(),
) {
    val isOwner: Boolean get() = role == SharedRoles.OWNER
    val canWrite: Boolean get() = role == SharedRoles.OWNER || role == SharedRoles.WRITER
    /** Names for the «Shared with …» chip: the members who joined (not the pending ones). */
    val activeNames: List<String> get() = members.filter { !it.pending && it.status == SharedStatus.ACTIVE }.map { it.label }
    /** The owner may invite while there is room (the owner counts as a member). */
    fun hasRoom(): Boolean = members.count { it.status == SharedStatus.ACTIVE || it.pending } + 1 < limits.maxMembers
}

@Serializable
data class SharedInvitation(
    @SerialName("folder_id") val folderId: String,
    @SerialName("folder_name") val folderName: String = "",
    @SerialName("invited_by") val invitedBy: String = "",
    @SerialName("invited_by_name") val invitedByName: String = "",
    val role: String = SharedRoles.WRITER,
    @SerialName("invited_at") val invitedAt: Double = 0.0,
) {
    val inviter: String get() = invitedByName.ifBlank { invitedBy }
}

@Serializable
data class SharedInvitations(val results: List<SharedInvitation> = emptyList())

@Serializable
data class InviteRequest(@SerialName("user_id") val userId: String, val role: String = SharedRoles.WRITER)

@Serializable
data class RoleRequest(val role: String)

/** The author of a message in a shared folder (`messages[].sender`, SPEC §805.4), or null. */
fun messageAuthor(sender: JsonElement?): String? {
    val o = sender as? JsonObject ?: return null
    val name = o["name"]?.jsonPrimitive?.contentOrNull?.trim().orEmpty()
    return name.ifEmpty { o["id"]?.jsonPrimitive?.contentOrNull?.trim().orEmpty() }.ifEmpty { null }
}

/** One person the owner can invite (`GET …/share-candidates`): user name and display name, nothing else. */
@Serializable
data class InvitablePerson(@SerialName("user_id") val userId: String, val name: String = "") {
    val label: String get() = name.ifBlank { userId }
}

@Serializable
data class InvitablePeople(val people: List<InvitablePerson> = emptyList())

/** The invitee picker's search: [query] matches the display name or the user name, any case, anywhere in them. */
fun List<InvitablePerson>.matching(query: String): List<InvitablePerson> {
    val q = query.trim().lowercase()
    if (q.isEmpty()) return this
    return filter { it.name.lowercase().contains(q) || it.userId.lowercase().contains(q) }
}
