// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.spaces

import io.github.enricof64.eri.chatui.ChatListView
import io.github.enricof64.eri.shared.history.ChatCategory
import io.github.enricof64.eri.shared.history.ConversationCreate
import io.github.enricof64.eri.shared.history.HistoryConversation
import io.github.enricof64.eri.shared.history.HistoryProject
import io.github.enricof64.eri.shared.spaces.SpaceRules

/**
 * The pure rules of work spaces in ERI Chat on iOS (SPEC §404). Same model as Android's `ChatSpaces` (SPEC §78): there is
 * no switcher, the chats of every space share one list and the space of a request is the open chat's.
 */
object ChatSpaceRules {
    /** The list filter's «Personal» choice; `null` = every space, a `ws_…` id = that work space. */
    const val PERSONAL = "personal"

    /** The work space of a chat row, or null (personal). */
    fun spaceOf(cv: HistoryConversation): String? = (cv.space?.id ?: cv.spaceId)?.takeIf(SpaceRules::isWorkId)

    /** The work space of a chat folder (project), or null (personal). */
    fun spaceOf(p: HistoryProject): String? = (p.space?.id ?: p.spaceId)?.takeIf(SpaceRules::isWorkId)

    /** A work chat only its author can see. */
    fun isPrivate(cv: HistoryConversation): Boolean = spaceOf(cv) != null && cv.visibility == "private"

    /**
     * The list of every space (no space header) answers only a plain list: not a search, not a narrowed view
     * (Android's `HistoryFilter.acrossSpaces`). Otherwise the person's own space is listed.
     */
    fun acrossSpaces(hasWork: Boolean, q: String?, view: ChatListView): Boolean = hasWork && q.isNullOrBlank() && view.acrossSpaces

    /**
     * The rows iOS can open. A work space's ERI Code session lives in the Code area, whose calls this screen does not aim
     * at a space yet, so it is left out of the list instead of opening into an error (SPEC §404.6).
     */
    fun visible(rows: List<HistoryConversation>): List<HistoryConversation> =
        rows.filterNot { spaceOf(it) != null && it.effectiveCategory == ChatCategory.CODE }

    /** The space filter chip: null = all, [PERSONAL], or a work space id. */
    fun matches(cv: HistoryConversation, selection: String?): Boolean = when (selection) {
        null -> true
        PERSONAL -> spaceOf(cv) == null
        else -> spaceOf(cv) == selection
    }

    /** Space names are written on the rows only when the person has two or more work spaces (Android's `labelsShown`). */
    fun namesShown(workSpaceIds: Collection<String>): Boolean = workSpaceIds.toSet().size > 1

    /** The first message of a chat in a work project: shared with the project (the default) or private to its author. */
    fun create(folderId: String, agentId: String?, private: Boolean): ConversationCreate =
        ConversationCreate(projectId = folderId, agentId = agentId, visibility = if (private) VISIBILITY_PRIVATE else VISIBILITY_PROJECT)

    const val VISIBILITY_PRIVATE = "private"
    const val VISIBILITY_PROJECT = "project"

    /** One block of the project picker: the projects of one space under that space's name. */
    data class ProjectGroup(val spaceId: String?, val title: String, val projects: List<HistoryProject>)

    /**
     * The picker's projects, grouped by space: Personal first, then each work space by name. Every project of every space the
     * person belongs to is a destination (a chat can be moved into any of them); system and archived ones are left out by the
     * caller. [personalTitle] / [workTitle] are the header texts ('Personal', 'Work: <name>'); [nameOf] knows the work spaces
     * the device has stored, a project's own `space.name` is the fallback. Empty groups are not returned.
     */
    fun groups(
        projects: List<HistoryProject>, personalTitle: String, workTitle: (name: String) -> String,
        nameOf: (spaceId: String) -> String? = { null },
    ): List<ProjectGroup> {
        val bySpace = projects.groupBy { spaceOf(it) }
        val personal = bySpace[null].orEmpty()
        val work = bySpace.filterKeys { it != null }.map { (sid, ps) ->
            val name = nameOf(sid!!)?.takeIf { it.isNotBlank() } ?: ps.firstNotNullOfOrNull { it.space?.name?.takeIf { n -> n.isNotBlank() } } ?: sid
            ProjectGroup(sid, workTitle(name), ps)
        }.sortedBy { it.title.lowercase() }
        return (if (personal.isEmpty()) emptyList() else listOf(ProjectGroup(null, personalTitle, personal))) + work
    }

    /** Headers are drawn only when there is more than one space to tell apart. */
    fun headersShown(groups: List<ProjectGroup>): Boolean = groups.size > 1
}
