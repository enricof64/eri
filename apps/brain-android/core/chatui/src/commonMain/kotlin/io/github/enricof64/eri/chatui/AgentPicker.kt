// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui

import io.github.enricof64.eri.chatui.panel.PanelRules
import io.github.enricof64.eri.shared.history.ChatAgent

/** What the agent picker shows (Android's `AgentPickerSheet`): the assistant, the recently used agents, then every agent. */
data class AgentPickerSections(val assistant: Boolean, val recent: List<ChatAgent>, val all: List<ChatAgent>)

object AgentPicker {
    const val RECENT_MAX = 3

    fun matches(name: String, description: String, query: String): Boolean {
        val words = query.trim().lowercase().split(Regex("\\s+")).filter { it.isNotEmpty() }
        if (words.isEmpty()) return true
        val hay = "$name $description".lowercase()
        return words.all { it in hay }
    }

    /** [agents] as the server lists them; archived and hidden ones are left out, a search shows no «recent». */
    fun sections(agents: List<ChatAgent>, query: String, assistantName: String): AgentPickerSections {
        val usable = PanelRules.galleryAgents(agents).filter { matches(it.name, it.description, query) }
        val recent = if (query.isNotBlank()) emptyList()
        else usable.filter { it.lastUsedAt != null }.sortedByDescending { it.lastUsedAt }.take(RECENT_MAX)
        return AgentPickerSections(assistant = matches(assistantName, "", query), recent = recent, all = usable)
    }

    /** The name of the agent [agentId] among [agents]; null = not in the list (an agent of someone else, or not loaded yet). */
    fun nameOf(agentId: String, agents: List<ChatAgent>): String? = agents.firstOrNull { it.id == agentId }?.name?.takeIf { it.isNotBlank() }

    /** The `agent_id` of a chat that has not been created yet: the agent, or «none» to keep a project's default agent off. */
    fun createAgentId(picked: ChatAgent?): String = picked?.id ?: io.github.enricof64.eri.chat.conversation.ConversationState.AGENT_NONE
}
