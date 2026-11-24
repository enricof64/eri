package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.data.AgentSource
import io.github.enricof64.eri.shared.history.AgentCatalogue
import io.github.enricof64.eri.shared.history.AgentModel
import io.github.enricof64.eri.shared.history.AgentTool
import io.github.enricof64.eri.shared.history.AgentWrite
import io.github.enricof64.eri.shared.history.ChatAgent
import io.github.enricof64.eri.shared.net.BrainApiException

// Fictional data only.

class FakeAgents : AgentSource {
    val agents = linkedMapOf<String, ChatAgent>()
    val writes = mutableListOf<AgentWrite>()
    var fail = false
    private var next = 0

    override suspend fun list(): List<ChatAgent> { if (fail) throw BrainApiException(0, "network", "offline"); return agents.values.toList() }
    override suspend fun catalogue() = AgentCatalogue(listOf(AgentTool("web_search")), listOf(AgentModel("m-fast", "fast")))
    override suspend fun create(body: AgentWrite): ChatAgent {
        if (fail) throw BrainApiException(422, "agents.tool_unknown", "unknown tool")
        writes += body
        return ChatAgent("a${next++}", name = body.name, tools = body.tools).also { agents[it.id] = it }
    }
    override suspend fun update(id: String, body: AgentWrite): ChatAgent {
        writes += body
        return agents.getValue(id).copy(name = body.name, tools = body.tools).also { agents[id] = it }
    }
    override suspend fun delete(id: String) { agents.remove(id) }
    val used = mutableListOf<String>()
    override suspend fun setHidden(id: String, hidden: Boolean): ChatAgent {
        if (fail) throw BrainApiException(0, "network", "offline")
        return agents.getValue(id).copy(hidden = hidden).also { agents[id] = it }
    }
    override suspend fun markUsed(id: String): ChatAgent { used += id; return agents.getValue(id) }
    override suspend fun duplicate(id: String, name: String?): ChatAgent {
        val src = agents.getValue(id)
        return src.copy(id = "a${next++}", name = name ?: src.name, owner = "me", shared = false, editable = true,
            visibility = "private").also { agents[it.id] = it }
    }
}
