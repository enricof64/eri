// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.panel

import io.github.enricof64.eri.shared.history.ChatAgent
import io.github.enricof64.eri.shared.history.HistoryProject
import io.github.enricof64.eri.shared.spaces.Space

/** The pure rules of the side panel's pages (unit-tested without a screen). */
object PanelRules {
    /** SPEC §290: the cross-space project list applies when the person has a work space (as Android's `everywhere`). */
    fun everywhere(spacesEnabled: Boolean, spaces: List<Space>): Boolean = spacesEnabled && spaces.any { it.isWork }

    /** The work space a project belongs to, or null (personal): the quiet «Work» marker of its row. */
    fun workSpaceId(p: HistoryProject): String? = (p.space?.id ?: p.spaceId)?.takeIf { it.isNotBlank() }

    fun isWork(p: HistoryProject): Boolean = workSpaceId(p) != null

    /**
     * ONE list (owner's rule, SPEC §290): never split into personal and work sections. Archived folders are not listed;
     * the system folders go last, the rest keep the server's order.
     */
    fun projectList(all: List<HistoryProject>): List<HistoryProject> {
        val live = all.filter { !it.archived }
        return live.filter { !it.system } + live.filter { it.system }
    }

    /** The agent gallery: only what the person can use and has not hidden; own first, then shared accounts', then published. */
    fun galleryAgents(all: List<ChatAgent>): List<ChatAgent> =
        all.filter { !it.archived && !it.hidden }
            .sortedWith(compareBy<ChatAgent>({ group(it) }, { it.name.lowercase() }))

    /** 0 = mine, 1 = of a shared account (editable), 2 = published by someone else. */
    fun group(a: ChatAgent): Int = if (!a.shared) 0 else if (a.editable) 1 else 2

    /** The avatar's glyph: the emoji, else the first letter of the name. */
    fun glyph(a: ChatAgent): String = a.emoji?.takeIf { it.isNotBlank() } ?: a.name.trim().firstOrNull()?.uppercase() ?: "?"
}
