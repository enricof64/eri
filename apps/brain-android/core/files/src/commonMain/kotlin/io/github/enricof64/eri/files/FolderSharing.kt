// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonPrimitive

/** A grant given directly on a folder (`members` of `GET /v1/files/{space}/items/{uid}/members`). The folder roles are read and write only. */
@Serializable
data class FolderGrant(
    val member: String,
    val role: String = "read",
    @SerialName("granted_by") val grantedBy: String = "",
    val ts: Long = 0,
) {
    val spaceRole: SpaceRole get() = SpaceRole.parse(role)
}

/**
 * A grant the folder has because of a parent folder or the space. The server's `from` is either the word `"space"` or an object
 * `{id, name}`: a shape that a typed field would reject, so it is kept as JSON and read through [viaSpace] and [viaFolderName].
 */
@Serializable
data class InheritedGrant(
    val member: String,
    val role: String = "read",
    val from: JsonElement? = null,
) {
    val spaceRole: SpaceRole get() = SpaceRole.parse(role)
    val viaSpace: Boolean get() = from is JsonPrimitive && from.contentOrNull == "space"
    val viaFolderName: String? get() = (from as? JsonObject)?.get("name")?.jsonPrimitive?.contentOrNull
}

/** The sheet of one folder. */
@Serializable
data class FolderMembers(
    val owner: String = "",
    val item: String = "",
    val members: List<FolderGrant> = emptyList(),
    val inherited: List<InheritedGrant> = emptyList(),
) {
    /** The role [member] already has on this folder from above (the maximum), or null. A direct grant that is not higher changes nothing. */
    fun inheritedRole(member: String): SpaceRole? =
        inherited.filter { it.member == member }.maxOfOrNull { it.spaceRole }
}
