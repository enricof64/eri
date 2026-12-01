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

    /** Chat folders a personal chat can be moved to: never a work project's (a chat does not change space). */
    fun movable(projects: List<HistoryProject>): List<HistoryProject> = projects.filter { spaceOf(it) == null }

    /**
     * Folders a chat of [chatSpaceId] (null = personal) can be filed in: its own space's, never another's — the server
     * refuses those (`history.project_other_space`), and the full list of every space holds them all.
     */
    fun movableFor(projects: List<HistoryProject>, chatSpaceId: String?): List<HistoryProject> {
        val here = chatSpaceId?.takeIf(SpaceRules::isWorkId)
        return projects.filter { spaceOf(it) == here }
    }
}
