// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.ui

import io.github.enricof64.eri.shared.history.ChatAgent
import io.github.enricof64.eri.shared.needsyou.NeedsYouAction

/** Where a tap on a row of the drawer's «Serve a te» card leads. Pure, so every server target is unit-tested. */
sealed interface NeedsYouDestination {
    data class Conversation(val id: String) : NeedsYouDestination
    /** An in-app page of the drawer's destinations. */
    data class Page(val page: DrawerPage) : NeedsYouDestination
    /** Managed on the web (settings are web-first): the web chat. */
    data object Web : NeedsYouDestination
    /** Nothing sensible to open: the drawer closes and a short notice says so. */
    data object Unavailable : NeedsYouDestination
    /**
     * A server approval with no conversation to open it in and no web address: say what to do (decide it in the
     * chat that raised it, or on the web), not the generic «nothing to open».
     */
    data object ApprovalElsewhere : NeedsYouDestination
}

enum class DrawerPage { SCHEDULES, PROPOSALS, ROSTER }

/** What this install offers (a null model/page is not offered). */
data class NeedsYouCapabilities(val proposals: Boolean, val schedules: Boolean, val roster: Boolean)

object DrawerRouting {
    /**
     * Server targets (brain-assist `needs_you.py`): approvals, conversation, agent_proposals, schedule, connector,
     * proactive, crew_run, code_session, finance (the last three have no in-app page: web). Never a silent no-op: an unknown target or an unoffered page falls back to the web, then to a notice.
     */
    fun route(action: NeedsYouAction, caps: NeedsYouCapabilities, webAvailable: Boolean): NeedsYouDestination {
        val web = if (webAvailable) NeedsYouDestination.Web else NeedsYouDestination.Unavailable
        return when (action.target) {
            "conversation" -> if (action.id.isNotBlank()) NeedsYouDestination.Conversation(action.id) else web
            "agent_proposals" -> if (caps.proposals) NeedsYouDestination.Page(DrawerPage.PROPOSALS) else web
            "schedule" -> if (caps.schedules) NeedsYouDestination.Page(DrawerPage.SCHEDULES) else web
            "proactive" -> if (caps.roster) NeedsYouDestination.Page(DrawerPage.ROSTER) else web
            // a chat approval carries its conversation (`conversation` target, above); the rest is web-only
            "approvals" -> if (webAvailable) NeedsYouDestination.Web else NeedsYouDestination.ApprovalElsewhere
            // connectors are managed on the web (no in-app page for them)
            "connector" -> web
            // crew gates, Code sessions without a chat and bank consents are decided on the web
            "crew_run", "code_session", "finance" -> web
            else -> web
        }
    }
}

/** The «Agenti» segment of the drawer's Recents control (client-side: the agent filter set to every agent). */
object DrawerAgentsTab {
    /** Every roster agent id (archived and hidden too: their old chats are agent chats). */
    fun allIds(agents: List<ChatAgent>?): Set<String> = agents.orEmpty().map { it.id }.filterTo(LinkedHashSet()) { it.isNotBlank() }

    /** The segment is lit while any agent filter is on. */
    fun active(selected: Set<String>): Boolean = selected.isNotEmpty()

    /** Tap on a chip: narrow to that agent; tapping the only selected one again goes back to every agent. */
    fun afterChip(selected: Set<String>, all: Set<String>, id: String): Set<String> =
        if (selected == setOf(id)) all else setOf(id)

    /** The chips offered: visible agents by name (a selected one stays even if archived or hidden). */
    fun chips(agents: List<ChatAgent>?, selected: Set<String>): List<ChatAgent> =
        agents.orEmpty().filter { it.id.isNotBlank() && ((!it.archived && !it.hidden) || it.id in selected) }.sortedBy { it.name.lowercase() }
}

/**
 * Whether the modal drawer may be swiped open/closed. With the artifact panel beside the chat the drawer's
 * whole-screen horizontal drag detector would grab scrolls inside the panel (long documents, wide tables), so
 * the drawer then opens only from the menu button; an already open drawer can still be swiped shut.
 */
object DrawerGestures {
    fun enabled(sideViewerOpen: Boolean, drawerOpen: Boolean): Boolean = drawerOpen || !sideViewerOpen
}
