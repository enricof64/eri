// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.panel

import io.github.enricof64.eri.chat.data.AgentSource
import io.github.enricof64.eri.chat.studio.StudioSource
import io.github.enricof64.eri.shared.automation.McpAgentDraft
import io.github.enricof64.eri.shared.history.AgentAutonomyCaps
import io.github.enricof64.eri.shared.history.AgentCatalogue
import io.github.enricof64.eri.shared.history.AgentRosterEntry
import io.github.enricof64.eri.shared.history.RosterPending
import io.github.enricof64.eri.shared.history.RosterUsage
import io.github.enricof64.eri.shared.history.AgentPreset
import io.github.enricof64.eri.shared.history.AgentPresetCard
import io.github.enricof64.eri.shared.history.AgentTemplate
import io.github.enricof64.eri.shared.history.AgentTemplates
import io.github.enricof64.eri.shared.history.AgentTool
import io.github.enricof64.eri.shared.history.AgentVersion
import io.github.enricof64.eri.shared.history.AgentWrite
import io.github.enricof64.eri.shared.history.ChatAgent
import io.github.enricof64.eri.shared.history.HubCatalog
import io.github.enricof64.eri.shared.history.InstructionsRequest
import io.github.enricof64.eri.shared.model.Integrations
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject

/**
 * The agents API of the `-eriDevFixture` run and of tests: the agents live in memory, so the shared gallery and Studio can be
 * driven for real (create, edit, duplicate, hide, delete, install a preset, import, export, restore a version).
 * Everything here is invented.
 */
class FixtureStudio(initial: List<ChatAgent>) {
    private val items = initial.toMutableList()
    private var next = 100
    private val versions = mutableMapOf<String, MutableList<AgentVersion>>()

    private fun find(id: String): Int = items.indexOfFirst { it.id == id }.also { require(it >= 0) { "no such agent" } }

    private fun made(id: String, w: AgentWrite, old: ChatAgent? = null): ChatAgent = (old ?: ChatAgent(id = id)).copy(
        name = w.name, description = w.description, emoji = w.emoji, color = w.color, instructions = w.instructions, model = w.model,
        tools = w.tools, knowledge = w.knowledge, starters = w.starters, visibility = w.visibility, sharedWith = w.sharedWith, owner = w.owner ?: old?.owner,
    )

    private fun remember(a: ChatAgent) {
        val list = versions.getOrPut(a.id) { mutableListOf() }
        list.add(0, AgentVersion(n = list.size + 1, createdAt = 1.0, createdBy = "you", name = a.name,
            snapshot = AgentPreset(name = a.name, emoji = a.emoji, color = a.color, description = a.description, instructions = a.instructions, starters = a.starters)))
    }

    val agents = object : AgentSource {
        override suspend fun list(): List<ChatAgent> = items.toList()
        override suspend fun roster(): List<AgentRosterEntry> = ROSTER
        override suspend fun openHome(id: String): String? = "fx-trip"
        override suspend fun catalogue(): AgentCatalogue = AgentCatalogue(
            autonomy = AgentAutonomyCaps(levels = listOf("off", "read", "propose", "act"), proposalsInbox = true, roster = true, homeChannel = true),
            tools = listOf(AgentTool(name = "web_search", description = "Web search", group = "builtin"), AgentTool(name = "notes", description = "Notes", group = "builtin")),
        )
        override suspend fun create(body: AgentWrite): ChatAgent = made("fx-new${next++}", body).also { items += it; remember(it) }
        override suspend fun update(id: String, body: AgentWrite): ChatAgent {
            val i = find(id)
            return made(id, body, items[i]).also { items[i] = it; remember(it) }
        }
        override suspend fun delete(id: String) { items.removeAll { it.id == id } }
        override suspend fun setHidden(id: String, hidden: Boolean): ChatAgent { val i = find(id); items[i] = items[i].copy(hidden = hidden); return items[i] }
        override suspend fun markUsed(id: String): ChatAgent { val i = find(id); items[i] = items[i].copy(lastUsedAt = 2.0); return items[i] }
        override suspend fun duplicate(id: String, name: String?): ChatAgent =
            items[find(id)].copy(id = "fx-new${next++}", name = name ?: "Copy", lastConversationId = null, lastUsedAt = null, shared = false, editable = true, owner = null)
                .also { items += it }
    }

    val studio = object : StudioSource {
        override suspend fun templates(lang: String): AgentTemplates = AgentTemplates(
            templates = listOf(
                AgentTemplate(id = "t-coach", emoji = "🎓", name = "Coach", description = "Asks questions and explains why.",
                    instructions = "You are {name}, a patient coach. Ask one question at a time.", starters = listOf("Help me practise")),
                AgentTemplate(id = "t-writer", emoji = "✍️", name = "Writer", description = "Drafts and edits text.", instructions = "You are {name}."),
            ),
            presets = listOf(
                AgentPresetCard(id = "eri-chef", name = "Chef", emoji = "🍳", description = "Menus and shopping lists.", installedId = "a-chef"),
                AgentPresetCard(id = "eri-travel", name = "Trip planner", emoji = "✈️", description = "Itineraries and checklists."),
            ),
        )
        override suspend fun hubCatalog(lang: String): HubCatalog = HubCatalog()
        override suspend fun integrations(): Integrations = Integrations(version = 1, webBase = null, items = emptyList(), errors = emptyList())
        override suspend fun installPreset(id: String, lang: String?): ChatAgent =
            ChatAgent(id = "fx-new${next++}", name = "Trip planner", emoji = "✈️", description = "Itineraries and checklists.").also { items += it }
        override suspend fun importPreset(preset: JsonObject, lang: String?): ChatAgent {
            val p = Json { ignoreUnknownKeys = true }.decodeFromJsonElement(AgentPreset.serializer(), preset)
            return ChatAgent(id = "fx-new${next++}", name = p.name.ifBlank { "Imported" }, emoji = p.emoji, description = p.description, instructions = p.instructions)
                .also { items += it }
        }
        override suspend fun export(id: String): JsonObject {
            val a = items[find(id)]
            return Json.encodeToJsonElement(AgentPreset.serializer(),
                AgentPreset(name = a.name, emoji = a.emoji, color = a.color, description = a.description, instructions = a.instructions, starters = a.starters)) as JsonObject
        }
        override suspend fun versions(id: String): List<AgentVersion> = versions[id].orEmpty()
        override suspend fun restoreVersion(id: String, n: Int): ChatAgent {
            val i = find(id)
            val s = versions[id].orEmpty().first { it.n == n }.snapshot
            items[i] = items[i].copy(name = s.name, description = s.description, instructions = s.instructions)
            return items[i]
        }
        override suspend fun writeInstructions(req: InstructionsRequest): String = "You are ${req.name ?: "an assistant"}. " + (req.goal ?: "Help the person.")
        override suspend fun agentDraft(serverId: String, lang: String): McpAgentDraft = McpAgentDraft(agent = AgentPreset(name = "From a tool source"))
    }

    companion object {
        /** The live roster of the fixture (the Writing coach waits for the person: two proposals). */
        val ROSTER = listOf(
            AgentRosterEntry(id = "a-chef", name = "Chef", emoji = "\uD83C\uDF73", state = "working", detail = "Weekly menu", autonomy = "propose",
                homeConversation = "fx-trip", usage = RosterUsage(runsToday = 3, capRuns = 6)),
            AgentRosterEntry(id = "a-coach", name = "Writing coach", state = "waiting_for_you", autonomy = "propose", pending = RosterPending(proposals = 2)),
        )
    }
}
