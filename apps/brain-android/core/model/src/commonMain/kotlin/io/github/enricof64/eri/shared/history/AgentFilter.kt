// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.history

import io.github.enricof64.eri.shared.profile.KeyValueStorage

/**
 * The agent filter of the chat lists (SPEC §432): one or more agents, plus the assistant itself («ERI»), and only the
 * chats held with them are listed. Shared by ERI Chat on Android and iOS; the web chat and the desktop app (which loads
 * the web chat) have the same rules in `eri-brain-dashboard/js/chat/agent-filter.js`. Pure, so it is unit-tested.
 */
object AgentFilter {
    /** The wire value of the assistant itself (a chat bound to no agent): the server's `agent=none`. */
    const val ASSISTANT = "none"

    /** One line of the menu: the assistant (id [ASSISTANT]) or an agent. */
    data class Option(val id: String, val name: String, val emoji: String?, val color: String?, val archived: Boolean = false) {
        val isAssistant: Boolean get() = id == ASSISTANT
        /** The avatar's glyph: the emoji, else the first letter of the name. */
        val glyph: String get() = emoji?.takeIf { it.isNotBlank() } ?: name.trim().firstOrNull()?.uppercase() ?: "?"
    }

    /** The `agent` query value: ids joined by commas, nothing = no parameter (null). */
    fun param(selected: Set<String>): String? = selected.filter { it.isNotBlank() }.takeIf { it.isNotEmpty() }?.joinToString(",")

    /**
     * What the menu offers: the assistant first, then the agents by name. Archived and hidden agents are left out,
     * except one that is selected (its old chats still exist: the person must be able to see and clear it).
     */
    fun options(agents: List<ChatAgent>, selected: Set<String>, assistantName: String): List<Option> {
        val listed = agents.filter { it.id.isNotBlank() && ((!it.archived && !it.hidden) || it.id in selected) }
            .sortedWith(compareBy({ it.archived }, { it.name.lowercase() }))
            .map { Option(it.id, it.name.ifBlank { it.id }, it.emoji, it.color, it.archived) }
        return listOf(Option(ASSISTANT, assistantName, null, null)) + listed
    }

    /** [id] flipped in [selected], keeping the order the person picked them in. */
    fun toggle(selected: Set<String>, id: String): Set<String> =
        if (id in selected) selected - id else if (id.isBlank()) selected else selected + id

    /** Whether [c] is a chat held with one of [selected] (the assistant when it is bound to no agent); empty = every chat. */
    fun matches(c: HistoryConversation, selected: Set<String>): Boolean {
        if (selected.isEmpty()) return true
        val agent = c.agentId?.takeIf { it.isNotBlank() }
        return if (agent == null) ASSISTANT in selected else agent in selected
    }

    /** Whether [c] is a chat held with an agent (bound to a non-blank agent id; the assistant is bound to none): the Agents segment's rule (SPEC §443). */
    fun isAgentChat(c: HistoryConversation): Boolean = !c.agentId.isNullOrBlank()

    /** The names of the [selected] ones for a sentence (the assistant's own name for [ASSISTANT]; an unknown id as it is). */
    fun names(selected: Set<String>, options: List<Option>, assistantName: String): List<String> =
        selected.map { id -> if (id == ASSISTANT) assistantName else options.firstOrNull { it.id == id }?.name ?: id }

    /** What the empty list says: a search and the agents together, the agents alone, or nothing special. */
    enum class Empty { NONE, AGENTS, AGENTS_AND_SEARCH }

    fun emptyKind(selected: Set<String>, searching: Boolean): Empty = when {
        selected.isEmpty() -> Empty.NONE
        searching -> Empty.AGENTS_AND_SEARCH
        else -> Empty.AGENTS
    }

    internal fun encode(selected: Set<String>): String = selected.joinToString("\n")

    internal fun decode(raw: String?): Set<String> =
        raw.orEmpty().split('\n').map { it.trim() }.filter { it.isNotEmpty() && it.length <= 64 }.toCollection(LinkedHashSet())
}

/** Where the selection of agents is kept on this device (per profile): it survives a restart and is never sent anywhere. */
interface AgentFilterStore {
    fun load(): Set<String>
    fun save(selected: Set<String>)
}

class MemoryAgentFilterStore(private var kept: Set<String> = emptySet()) : AgentFilterStore {
    override fun load(): Set<String> = kept
    override fun save(selected: Set<String>) { kept = selected }
}

/** The same in the app's key-value storage ([key] is one per profile). An unreadable value is an empty selection. */
class KeyValueAgentFilterStore(private val storage: KeyValueStorage, private val key: String = "eri.chat.agent_filter") : AgentFilterStore {
    override fun load(): Set<String> = runCatching { AgentFilter.decode(storage.getString(key)) }.getOrDefault(emptySet())
    override fun save(selected: Set<String>) {
        runCatching { storage.putString(key, AgentFilter.encode(selected).takeIf { it.isNotEmpty() }) }
    }
}

/**
 * The agent filter of one profile: `eri.chat.agent_filter.<profile>` (the key Android uses). The first profile that asks takes over the old,
 * unscoped selection (it was the only profile's) and the old key is emptied, so another profile never sees agent ids that are not its own.
 */
fun profileAgentFilterStore(storage: KeyValueStorage, profileId: String): AgentFilterStore {
    val key = "$LEGACY_AGENT_FILTER_KEY.$profileId"
    if (storage.getString(key) == null) {
        storage.getString(LEGACY_AGENT_FILTER_KEY)?.let { old ->
            storage.putString(key, old)
            storage.putString(LEGACY_AGENT_FILTER_KEY, null)
        }
    }
    return KeyValueAgentFilterStore(storage, key)
}

private const val LEGACY_AGENT_FILTER_KEY = "eri.chat.agent_filter"
