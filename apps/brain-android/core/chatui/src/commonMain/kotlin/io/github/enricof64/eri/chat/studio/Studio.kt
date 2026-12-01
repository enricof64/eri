// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.studio

import io.github.enricof64.eri.chat.agents.AgentForm
import io.github.enricof64.eri.chat.agents.ToolsMode
import io.github.enricof64.eri.shared.automation.McpServer
import io.github.enricof64.eri.shared.automation.McpServerType
import io.github.enricof64.eri.shared.automation.McpTemplate
import io.github.enricof64.eri.shared.history.AgentPreset
import io.github.enricof64.eri.shared.history.AgentTemplate
import io.github.enricof64.eri.shared.history.AgentTool
import io.github.enricof64.eri.shared.history.ChatAgent
import io.github.enricof64.eri.shared.model.Integration
import io.github.enricof64.eri.shared.model.IntegrationState
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive

// Agent Studio (SPEC §17.7, §19.8) — the pure part, unit-tested without
// Android: the Studio's lists, the tool picker grouped by source, the portable
// preset format, tool-source states and templates. Mirrors the web's
// mem0-dashboard/js/chat/studio.js. The screens are ui/StudioUi.kt.

enum class StudioTab { AGENTS, PRESETS, SOURCES, SKILLS }

enum class ToolGroupKind { BUILTIN, SERVER, DEVICE }

/**
 * A group of the tool picker: ERI's built-in tools, one connected server, or
 * the phone. [pattern] selects the whole group (`oapi__chef__*`, `device:*`),
 * so tools the server adds later are included too; built-in tools have none.
 */
data class ToolGroup(
    val key: String,
    val kind: ToolGroupKind,
    val tools: List<AgentTool>,
    val server: String = "",
    val slug: String = "",
    val serverId: String = "",
    val protocol: String = McpServerType.MCP,
    val pattern: String? = null,
)

enum class GroupState { ALL, SOME, NONE }

/** A tool source's state at a glance. */
enum class SourceState { OFF, ERROR, PENDING, NO_TOOLS, OK }

/** The Studio's agent list: mine, of my shared accounts, published by others. */
data class StudioLists(val mine: List<ChatAgent>, val shared: List<ChatAgent>, val others: List<ChatAgent>)

/** A preset file read for import: the preset (only its known keys) or why not. */
sealed interface PresetParse {
    data class Ok(val preset: JsonObject, val name: String) : PresetParse
    /** `size` · `json` · `shape` · `name` */
    data class Invalid(val reason: String) : PresetParse
}

object Studio {
    const val DEVICE_ALL = "device:*"
    const val PRESET_MAX_BYTES = 64_000
    /** The keys of the packaged agents' JSON (+ `knowledge` when set). */
    val PRESET_KEYS = listOf("name", "emoji", "color", "description", "visibility", "model", "tools", "starters", "instructions", "knowledge")
    /** The instruction template that wants no tools at all. */
    const val WRITER_TEMPLATE = "writer"

    private val pretty = Json { prettyPrint = true }

    fun serverPrefix(protocol: String?): String = if (protocol == McpServerType.OPENAPI) "oapi__" else "mcp__"

    /** The pattern that selects every tool of a server. */
    fun serverPattern(protocol: String?, slug: String): String = "${serverPrefix(protocol)}${slug}__*"

    fun lists(agents: List<ChatAgent>): StudioLists {
        val live = agents.filter { !it.archived }.sortedBy { it.name.lowercase() }
        return StudioLists(
            mine = live.filter { !it.shared },
            shared = live.filter { it.shared && it.editable },
            others = live.filter { it.shared && !it.editable },
        )
    }

    /**
     * The catalogue (`GET /v1/agents/tools`) by source: built-in tools, then one
     * group per connected server (by name), then the phone (always present).
     */
    fun toolGroups(catalogue: List<AgentTool>): List<ToolGroup> {
        val builtin = mutableListOf<AgentTool>()
        val device = mutableListOf<AgentTool>()
        val servers = linkedMapOf<String, MutableList<AgentTool>>()
        for (t in catalogue) {
            if (t.name.isBlank()) continue
            when (t.kind) {
                "device" -> if (t.name != DEVICE_ALL) device += t
                "mcp" -> {
                    val slug = t.serverSlug ?: t.name.split("__").getOrNull(1).orEmpty()
                    val key = t.group ?: "${t.protocol ?: McpServerType.MCP}:$slug"
                    servers.getOrPut(key) { mutableListOf() } += t
                }
                else -> builtin += t
            }
        }
        val serverGroups = servers.map { (key, tools) ->
            val first = tools.first()
            val slug = first.serverSlug ?: first.name.split("__").getOrNull(1).orEmpty()
            val protocol = first.protocol ?: McpServerType.MCP
            ToolGroup(key, ToolGroupKind.SERVER, tools, server = first.server ?: slug, slug = slug,
                serverId = first.serverId.orEmpty(), protocol = protocol, pattern = serverPattern(protocol, slug))
        }.sortedBy { it.server.lowercase() }
        val out = mutableListOf<ToolGroup>()
        if (builtin.isNotEmpty()) out += ToolGroup("builtin", ToolGroupKind.BUILTIN, builtin)
        out += serverGroups
        out += ToolGroup("device", ToolGroupKind.DEVICE, device, pattern = DEVICE_ALL)
        return out
    }

    /** Selected directly or through its group's pattern. */
    fun isSelected(selected: Set<String>, name: String, group: ToolGroup?): Boolean =
        name in selected || (group?.pattern != null && group.pattern in selected)

    fun groupState(group: ToolGroup, selected: Set<String>): GroupState {
        if (group.pattern != null && group.pattern in selected) return GroupState.ALL
        val n = group.tools.count { it.name in selected }
        return when {
            n == 0 -> GroupState.NONE
            n == group.tools.size && group.pattern == null -> GroupState.ALL
            else -> GroupState.SOME
        }
    }

    /** A whole group on or off: a server or the phone through its pattern, built-in tools one by one. */
    fun toggleGroup(selected: Set<String>, group: ToolGroup, on: Boolean): Set<String> {
        val names = group.tools.map { it.name }.toSet()
        val out = selected.filterTo(LinkedHashSet()) { it !in names && it != group.pattern }
        if (on) {
            if (group.pattern != null) out += group.pattern else out += names
        }
        return out
    }

    /** One tool on or off; unticking one inside a group selected by its pattern expands the pattern. */
    fun toggleTool(selected: Set<String>, name: String, group: ToolGroup?, on: Boolean): Set<String> {
        val pattern = group?.pattern
        if (pattern != null && pattern in selected) {
            if (on) return selected
            val out = selected.filterTo(LinkedHashSet()) { it != pattern }
            group.tools.map { it.name }.filter { it != name }.forEach { out += it }
            return out
        }
        val out = selected.filterTo(LinkedHashSet()) { it != name }
        if (on) out += name
        return out
    }

    /** Selected entries the catalogue does not list (patterns, tools of servers not connected). */
    fun extraSelected(selected: Set<String>, groups: List<ToolGroup>): List<String> {
        val known = HashSet<String>()
        groups.forEach { g -> g.pattern?.let(known::add); g.tools.forEach { known += it.name } }
        return selected.filter { it !in known }
    }

    /** A preset file's text → the preset with only its known keys, or why not. */
    fun parsePreset(text: String): PresetParse {
        if (text.length > PRESET_MAX_BYTES) return PresetParse.Invalid("size")
        val el = try {
            Json.parseToJsonElement(text)
        } catch (_: Exception) {
            return PresetParse.Invalid("json")
        }
        val o = el as? JsonObject ?: return PresetParse.Invalid("shape")
        val name = (o["name"] as? JsonPrimitive)?.takeIf { it.isString }?.content?.trim().orEmpty()
        if (name.isEmpty()) return PresetParse.Invalid("name")
        val tools = o["tools"]
        if (tools != null && tools !is JsonNull && tools !is JsonArray) return PresetParse.Invalid("shape")
        return PresetParse.Ok(JsonObject(o.filterKeys { it in PRESET_KEYS }), name)
    }

    /** `ERI Chef` → `eri-chef.agent.json`. */
    fun exportFileName(name: String): String {
        val base = foldAccents(name).lowercase()
            .replace(Regex("[^a-z0-9]+"), "-").trim('-').take(40).trim('-')
        return base.ifEmpty { "agent" } + ".agent.json"
    }

    /** Latin letters without their accents (`Caffè` → `Caffe`): no `java.text.Normalizer` in shared code. */
    private fun foldAccents(s: String): String {
        val from = "ÀÁÂÃÄÅàáâãäåÇçÈÉÊËèéêëÌÍÎÏìíîïÑñÒÓÔÕÖØòóôõöøÙÚÛÜùúûüÝýÿ"
        val to = "AAAAAAaaaaaaCcEEEEeeeeIIIIiiiiNnOOOOOOooooooUUUUuuuuYyy"
        return buildString { for (ch in s) { val i = from.indexOf(ch); append(if (i >= 0) to[i] else ch) } }
    }

    /** The exported preset as a readable file. */
    fun exportText(preset: JsonObject): String = pretty.encodeToString(JsonObject.serializer(), preset) + "\n"

    fun sourceState(s: McpServer): SourceState = when {
        !s.enabled -> SourceState.OFF
        !s.lastError.isNullOrBlank() -> SourceState.ERROR
        s.toolsFetchedAt == null -> SourceState.PENDING
        s.toolsAvailable == 0 -> SourceState.NO_TOOLS
        else -> SourceState.OK
    }

    /** Templates by group, in the server's group order; empty groups dropped. */
    fun groupTemplates(templates: List<McpTemplate>, groups: List<String>): List<Pair<String, List<McpTemplate>>> {
        // the server's order first, then any group it did not list (newer server)
        val order = (groups + templates.map { it.group }).distinct()
        return order.map { g -> g to templates.filter { it.group == g } }.filter { it.second.isNotEmpty() }
    }

    /**
     * A template's form values → (values, missing required keys). A field left
     * empty takes its default; a secret is never defaulted.
     */
    fun templateValues(t: McpTemplate, raw: Map<String, String>): Pair<Map<String, String>, List<String>> {
        val values = linkedMapOf<String, String>()
        val missing = mutableListOf<String>()
        for (f in t.fields) {
            val v = raw[f.key].orEmpty().trim().ifEmpty { f.default }
            if (f.required && v.isEmpty()) missing += f.key
            if (v.isNotEmpty()) values[f.key] = v
        }
        return values to missing
    }

    /** Agents whose tools reach a server (by its slug and protocol). */
    fun agentsUsing(agents: List<ChatAgent>, slug: String, protocol: String?): List<ChatAgent> {
        val prefix = "${serverPrefix(protocol)}${slug}__"
        return agents.filter { a -> a.tools?.any { it.startsWith(prefix) } == true }
    }

    /** Tool servers (slugs) a preset's tools need (`oapi__chef__…` → `chef`). */
    fun serversNeeded(tools: List<String>?): List<String> =
        tools.orEmpty().mapNotNull { SERVER_RX.find(it)?.groupValues?.get(2) }.distinct()

    private val SERVER_RX = Regex("^(mcp|oapi)__([a-z0-9][a-z0-9-]{0,23})__")

    /** The builder pre-filled from a preset (a server's agent draft, a packaged agent). */
    fun formOf(p: AgentPreset): AgentForm = AgentForm(
        name = p.name,
        description = p.description,
        emoji = p.emoji.orEmpty(),
        color = p.color,
        instructions = p.instructions,
        model = p.model,
        toolsMode = when {
            p.tools == null -> ToolsMode.ALL
            p.tools!!.isEmpty() -> ToolsMode.NONE
            else -> ToolsMode.CUSTOM
        },
        tools = p.tools.orEmpty().toCollection(LinkedHashSet()),
        starters = p.starters.joinToString("\n"),
        knowledge = p.knowledge.joinToString("\n") { it.line },
        visibility = AgentForm.PRIVATE,
    )

    /** A new agent from an instruction template («Usa»). */
    fun formOf(t: AgentTemplate): AgentForm = applyTemplate(AgentForm(), t)

    /**
     * The template into the form: empty name/emoji/description/starters take the
     * template's, the instructions are replaced (`{name}` = the agent's name),
     * the tools only when the template chooses some (or none, for the writer).
     */
    fun applyTemplate(f: AgentForm, t: AgentTemplate): AgentForm {
        val name = f.name.trim().ifEmpty { t.name }
        var out = f.copy(
            name = name,
            emoji = f.emoji.ifBlank { t.emoji.orEmpty() },
            description = f.description.ifBlank { t.description },
            instructions = t.instructions.replace("{name}", name),
            starters = f.starters.ifBlank { t.starters.joinToString("\n") },
        )
        if (t.tools.isNotEmpty() || t.id == WRITER_TEMPLATE) {
            out = out.copy(toolsMode = if (t.tools.isEmpty()) ToolsMode.NONE else ToolsMode.CUSTOM,
                tools = t.tools.toCollection(LinkedHashSet()))
        }
        return out
    }

    /** Integration covering a template, or null if not connected/provided. */
    fun integratedFor(templateId: String, items: List<Integration>): Integration? =
        items.firstOrNull { it.template == templateId && (it.state == IntegrationState.CONNECTED || it.state == IntegrationState.PROVIDED_BY_SERVER) }
}
