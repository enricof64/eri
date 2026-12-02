// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.tasks.data

import io.github.enricof64.eri.shared.model.BrainJson
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

// «Tutto»: the person's tasks and tickets in one list (server `GET /v1/items`, read only). Storage is NOT unified: the
// tasks are the phone's own copy (they sync by ctag and work offline); the tickets are the last answer of the server,
// kept so the list still shows them (marked «not updated») when the network is away.

/** What a project can hold: tasks everywhere, tickets only where it has a code base or a tracker (the server decides). */
@Serializable
data class ProjectCaps(val tasks: Boolean = true, val tickets: Boolean = false)

/** A project as an item names it. */
@Serializable
data class ItemProject(
    val id: String = "",
    val key: String? = null,
    val name: String? = null,
    @SerialName("space_id") val spaceId: String? = null,
    val capabilities: ProjectCaps = ProjectCaps(),
)

@Serializable
data class ItemStatus(val category: String = "open", val name: String = "")

/** One row of `GET /v1/items`. The app reads tickets from it (type `ticket`); a task row is the same shape for other clients. */
@Serializable
data class RemoteItem(
    /** `task:<ref>` or `ticket:<id>`. */
    val id: String = "",
    val type: String = "",
    val title: String = "",
    val description: String = "",
    val project: ItemProject? = null,
    @SerialName("project_missing") val projectMissing: Boolean = false,
    val due: String? = null,
    val status: ItemStatus = ItemStatus(),
    val assignee: String? = null,
    /** `none|low|medium|high|urgent`. */
    val priority: String = "none",
    val labels: List<String> = emptyList(),
    val updated: String? = null,
    /** Tickets: `ACME-12`, the work space and where the ticket opens (ERI Brain). */
    val key: String? = null,
    @SerialName("space_id") val spaceId: String? = null,
    @SerialName("space_name") val spaceName: String? = null,
    @SerialName("deep_link") val deepLink: String? = null,
    /** Tasks: what the native `/v1/tasks/lists/{list}/tasks/{id}` route needs (the id of the item is the ref). */
    val ref: String? = null,
    @SerialName("task_id") val taskId: String? = null,
    @SerialName("list_id") val listId: String? = null,
    val etag: String? = null,
)

@Serializable
data class PartialSpace(@SerialName("space_id") val spaceId: String = "", val error: String = "")

@Serializable
data class ItemsResponse(
    val items: List<RemoteItem> = emptyList(),
    val total: Int = 0,
    val truncated: Boolean = false,
    /** Work spaces that did not answer: their tickets are missing from [items], the rest is complete. */
    val partial: List<PartialSpace> = emptyList(),
    @SerialName("tasks_available") val tasksAvailable: Boolean = true,
)

/** A project the person may assign a task to (`GET /v1/items/projects`). */
@Serializable
data class ProjectChoice(
    val id: String = "",
    val key: String? = null,
    val name: String = "",
    @SerialName("space_id") val spaceId: String = "",
    @SerialName("space_name") val spaceName: String = "",
    @SerialName("space_kind") val spaceKind: String? = null,
    val capabilities: ProjectCaps = ProjectCaps(),
) {
    /** «Acme Care · Lavoro»: the name, and the space when it is a work one. */
    val label: String get() = if (spaceKind == "work" && spaceName.isNotBlank()) "$name · $spaceName" else name
}

@Serializable
data class ProjectChoices(val projects: List<ProjectChoice> = emptyList(), val partial: List<String> = emptyList())

/** The last good answers, kept in the task store's meta so «Tutto» still has the tickets and the project names offline. */
@Serializable
data class CachedTickets(val items: List<RemoteItem> = emptyList(), val at: Long = 0, val partial: List<PartialSpace> = emptyList())

object ItemsCache {
    const val META_TICKETS = "items.tickets"
    const val META_PROJECTS = "items.projects"

    fun encodeTickets(c: CachedTickets): String = BrainJson.encodeToString(CachedTickets.serializer(), c)
    fun decodeTickets(s: String?): CachedTickets? =
        s?.let { runCatching { BrainJson.decodeFromString(CachedTickets.serializer(), it) }.getOrNull() }

    fun encodeProjects(p: List<ProjectChoice>): String =
        BrainJson.encodeToString(kotlinx.serialization.builtins.ListSerializer(ProjectChoice.serializer()), p)

    fun decodeProjects(s: String?): List<ProjectChoice> = s?.let {
        runCatching { BrainJson.decodeFromString(kotlinx.serialization.builtins.ListSerializer(ProjectChoice.serializer()), it) }.getOrNull()
    }.orEmpty()
}
