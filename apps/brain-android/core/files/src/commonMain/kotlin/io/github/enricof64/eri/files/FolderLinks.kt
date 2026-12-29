// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

/** Where a link points, as the server resolved it FOR THIS PERSON (SPEC 1012). Absent when the person may not read the target. */
@Serializable
data class LinkTarget(
    val space: String,
    val id: String,
    val name: String,
    @SerialName("parent_name") val parentName: String? = null,
)

/**
 * A shortcut to a folder that lives elsewhere, listed inside a project folder of a `projects` space. It is not a file or a folder of the
 * tree: no sync, no pin, no upload. [state] is `ok` or `unavailable`; an unavailable link says nothing about WHY (deleted, moved out of
 * reach and "no permission" look the same). A link grants nothing: opening it shows what the person could already open.
 */
@Serializable
data class FolderLink(
    val id: Long,
    val label: String,
    val state: String = "unavailable",
    val target: LinkTarget? = null,
    /** Present only for a person who may write the project folder. */
    @SerialName("created_by") val createdBy: String? = null,
    val ts: Long = 0,
) {
    val available: Boolean get() = state == "ok" && target != null
}

@Serializable
data class LinksResponse(val folder: String = "", val writable: Boolean = false, val links: List<FolderLink> = emptyList())

/** A shortcut of the person to any folder: private, cross-space, a link and not a copy. */
@Serializable
data class FavouriteFolder(
    val id: Long,
    val label: String,
    val state: String = "unavailable",
    val target: LinkTarget? = null,
    val ts: Long = 0,
) {
    val available: Boolean get() = state == "ok" && target != null
}

@Serializable
data class FavouritesResponse(val favourites: List<FavouriteFolder> = emptyList())

object FolderLinks {
    /** The kind of a space that holds project folders (the server's `space.kind`). Only there are links listed or added. */
    const val PROJECTS_KIND = "projects"

    /** Available links first, in the order the server gave them; the ones that are not available last, so a broken one never leads the list. */
    fun order(l: List<FolderLink>): List<FolderLink> = l.filter { it.available } + l.filter { !it.available }

    /** The crumbs that open [t] below [stack]: Back returns to the project folder, and the paths below the target are relative to it. */
    fun crumbsFor(stack: List<Crumb>, t: LinkTarget): List<Crumb> = stack + Crumb(t.space, t.id, "", t.name)
}
