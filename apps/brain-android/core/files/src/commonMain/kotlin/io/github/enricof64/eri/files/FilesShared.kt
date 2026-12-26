// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

/**
 * One folder another person shared with the caller (`with_me` of `GET /v1/files/shared`, docs/dev/eri-files-folder-sharing.md).
 * [item] is the folder's id: the caller lists it with `tree?parent=<item>` and sees paths relative to it, never what is above it.
 */
@Serializable
data class SharedFolder(
    val space: String,
    val item: String,
    val name: String,
    /** `read` or `write` (folder roles have no `owner`). */
    val role: String = "read",
    /** The scope that owns the space; empty when the server does not say. */
    val owner: String = "",
) {
    val spaceRole: SpaceRole get() = SpaceRole.parse(role)
}

/** The answer of `GET /v1/files/shared`. Only `with_me` is read here; `by_me` belongs to the owner's sheet of a folder. */
@Serializable
data class SharedResponse(@SerialName("with_me") val withMe: List<SharedFolder> = emptyList())

object SharedFolders {
    /** By name without regard to case, then by owner and space, so two folders called the same keep a fixed order. */
    fun order(l: List<SharedFolder>): List<SharedFolder> =
        l.sortedWith(compareBy<SharedFolder>({ it.name.lowercase() }, { it.owner.lowercase() }, { it.space }, { it.item }))

    /** What a person may do inside a shared root. The app reads only: how a folder-only member addresses the PATH of a write is not in the documented API yet. */
    val ROLE_IN_APP: SpaceRole = SpaceRole.READ
}
