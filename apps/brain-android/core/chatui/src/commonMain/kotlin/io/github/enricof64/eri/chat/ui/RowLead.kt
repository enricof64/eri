// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.ui

import io.github.enricof64.eri.shared.history.AgentFilter
import io.github.enricof64.eri.shared.history.HistoryConversation
import io.github.enricof64.eri.chat.history.RowKind

/**
 * What a chat-list row shows on its left and next to its title (SPEC §443, §78.4). Pure: unit-tested.
 *
 * `HistoryConversation.voice` means «at least one turn was sent with `input: voice`»: a spoken chat (the pill, the
 * voice chat) AND a typed chat where the person only dictated a message. It says nothing about WHO the chat is with,
 * so it never replaces the icon of an agent chat: it becomes a small marker beside the title.
 */
object RowLead {
    enum class Lead { PROJECT_BADGE, AGENT, VOICE, KIND }

    /** The left icon. A chat with an agent always shows the agent (its emoji, else the robot), spoken or not. */
    fun lead(c: HistoryConversation, kind: RowKind, hasProject: Boolean): Lead = when {
        kind == RowKind.PROJECT && hasProject -> Lead.PROJECT_BADGE
        kind == RowKind.CHAT && AgentFilter.isAgentChat(c) -> Lead.AGENT
        c.voice && kind == RowKind.CHAT -> Lead.VOICE
        else -> Lead.KIND
    }

    /** The small voice marker before the title: wherever the left icon is not already the voice icon. */
    fun voiceMarker(c: HistoryConversation, kind: RowKind, hasProject: Boolean): Boolean =
        c.voice && lead(c, kind, hasProject) != Lead.VOICE && (kind == RowKind.PROJECT || kind == RowKind.CHAT)
}
