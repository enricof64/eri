package io.github.enricof64.eri.chat.data

import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.history.AgentCatalogue
import io.github.enricof64.eri.shared.history.AgentRosterEntry
import io.github.enricof64.eri.shared.history.AgentWrite
import io.github.enricof64.eri.shared.history.ChatAgent

/** What the agents screen and the picker need from `/v1/agents` (SPEC §17); a fake in tests. */
interface AgentSource {
    suspend fun list(): List<ChatAgent>
    suspend fun catalogue(): AgentCatalogue
    suspend fun create(body: AgentWrite): ChatAgent
    suspend fun update(id: String, body: AgentWrite): ChatAgent
    suspend fun delete(id: String)
    suspend fun setHidden(id: String, hidden: Boolean): ChatAgent
    suspend fun markUsed(id: String): ChatAgent
    suspend fun duplicate(id: String, name: String?): ChatAgent

    /** SPEC §425: the agents with their live state (404 `agents.roster_off` when the server has it off). */
    suspend fun roster(): List<AgentRosterEntry> = emptyList()

    /** SPEC §425: the id of the agent's home conversation (created and pinned if missing), or null. */
    suspend fun openHome(id: String): String? = null
}

/** The real one: the agents API of the ACTIVE profile. */
class ApiAgentSource(private val repository: BrainRepository) : AgentSource {
    override suspend fun list() = repository.agents().list()
    override suspend fun catalogue() = repository.agents().catalogue()
    override suspend fun create(body: AgentWrite) = repository.agents().create(body)
    override suspend fun update(id: String, body: AgentWrite) = repository.agents().update(id, body)
    override suspend fun delete(id: String) = repository.agents().delete(id)
    override suspend fun setHidden(id: String, hidden: Boolean) = repository.agents().setHidden(id, hidden)
    override suspend fun markUsed(id: String) = repository.agents().markUsed(id)
    override suspend fun duplicate(id: String, name: String?) = repository.agents().duplicate(id, name)
    override suspend fun roster() = repository.agents().roster().agents
    override suspend fun openHome(id: String): String? = repository.agents().openHome(id).conversationId.ifBlank { null }
}
