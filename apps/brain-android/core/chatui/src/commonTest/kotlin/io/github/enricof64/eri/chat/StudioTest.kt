// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.agents.AgentForm
import io.github.enricof64.eri.chat.agents.ToolsMode
import io.github.enricof64.eri.chat.studio.DraftTarget
import io.github.enricof64.eri.chat.studio.GroupState
import io.github.enricof64.eri.chat.studio.PresetParse
import io.github.enricof64.eri.chat.studio.SourceState
import io.github.enricof64.eri.chat.studio.Studio
import io.github.enricof64.eri.chat.studio.StudioSource
import io.github.enricof64.eri.chat.studio.StudioViewModel
import io.github.enricof64.eri.chat.studio.ToolGroupKind
import io.github.enricof64.eri.shared.automation.McpAgentDraft
import io.github.enricof64.eri.shared.automation.McpServer
import io.github.enricof64.eri.shared.automation.McpTemplate
import io.github.enricof64.eri.shared.automation.McpTemplateField
import io.github.enricof64.eri.shared.history.AgentPreset
import io.github.enricof64.eri.shared.history.AgentPresetCard
import io.github.enricof64.eri.shared.history.AgentTemplate
import io.github.enricof64.eri.shared.history.AgentTemplates
import io.github.enricof64.eri.shared.history.AgentTool
import io.github.enricof64.eri.shared.history.AgentVersion
import io.github.enricof64.eri.shared.history.ChatAgent
import io.github.enricof64.eri.shared.history.HubCatalog
import io.github.enricof64.eri.shared.history.InstructionsRequest
import io.github.enricof64.eri.shared.model.Integrations
import io.github.enricof64.eri.shared.net.BrainApiException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.launch
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlin.test.AfterTest
import kotlin.test.BeforeTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertIs
import kotlin.test.assertNull
import kotlin.test.assertTrue

// Agent Studio (SPEC §17.7, §19.8). Fictional data only.

class StudioHelpersTest {
    private val catalogue = listOf(
        AgentTool("web_search", kind = "server", group = "builtin"),
        AgentTool("ask_user", kind = "server", group = "builtin"),
        AgentTool("oapi__chef__list", kind = "mcp", server = "ERI Chef", protocol = "openapi", group = "openapi:chef",
            serverId = "s1", serverSlug = "chef", tool = "list", risk = "read"),
        AgentTool("oapi__chef__add", kind = "mcp", server = "ERI Chef", protocol = "openapi", group = "openapi:chef",
            serverId = "s1", serverSlug = "chef", tool = "add", risk = "write", needsApproval = true),
        AgentTool("mcp__bees__hive", kind = "mcp", server = "Apiary", protocol = "mcp", group = "mcp:bees", serverSlug = "bees", tool = "hive"),
        AgentTool("device:timer", kind = "device", group = "device"),
        AgentTool("device:*", kind = "device", group = "device"),
    )

    @Test fun toolsAreGroupedBySource() {
        val g = Studio.toolGroups(catalogue)
        assertEquals(listOf(ToolGroupKind.BUILTIN, ToolGroupKind.SERVER, ToolGroupKind.SERVER, ToolGroupKind.DEVICE), g.map { it.kind })
        // servers by name: Apiary before ERI Chef
        assertEquals(listOf("Apiary", "ERI Chef"), g.filter { it.kind == ToolGroupKind.SERVER }.map { it.server })
        assertEquals("oapi__chef__*", g[2].pattern)
        assertEquals("mcp__bees__*", g[1].pattern)
        assertEquals("device:*", g.last().pattern)
        assertEquals(listOf("device:timer"), g.last().tools.map { it.name })
        assertNull(g[0].pattern)
        // the phone group is there even with no phone action listed
        assertEquals(ToolGroupKind.DEVICE, Studio.toolGroups(emptyList()).single().kind)
    }

    @Test fun aWholeServerIsItsPatternAndUntickingOneExpandsIt() {
        val chef = Studio.toolGroups(catalogue).first { it.slug == "chef" }
        var sel = Studio.toggleGroup(setOf("web_search", "oapi__chef__list"), chef, on = true)
        assertEquals(setOf("web_search", "oapi__chef__*"), sel)
        assertEquals(GroupState.ALL, Studio.groupState(chef, sel))
        assertTrue(Studio.isSelected(sel, "oapi__chef__add", chef))
        sel = Studio.toggleTool(sel, "oapi__chef__add", chef, on = false)
        assertEquals(setOf("web_search", "oapi__chef__list"), sel)
        assertEquals(GroupState.SOME, Studio.groupState(chef, sel))
        sel = Studio.toggleGroup(sel, chef, on = false)
        assertEquals(setOf("web_search"), sel)
        assertEquals(GroupState.NONE, Studio.groupState(chef, sel))
    }

    @Test fun builtinToolsAreSelectedOneByOne() {
        val builtin = Studio.toolGroups(catalogue).first()
        val all = Studio.toggleGroup(emptySet(), builtin, on = true)
        assertEquals(setOf("web_search", "ask_user"), all)
        assertEquals(GroupState.ALL, Studio.groupState(builtin, all))
        assertEquals(setOf("ask_user"), Studio.toggleTool(all, "web_search", builtin, on = false))
    }

    @Test fun extraSelectedAreThoseTheCatalogueDoesNotKnow() {
        val g = Studio.toolGroups(catalogue)
        assertEquals(listOf("oapi__finance__*", "web_*"),
            Studio.extraSelected(setOf("web_search", "oapi__finance__*", "oapi__chef__*", "web_*"), g))
    }

    @Test fun presetFilesAreChecked() {
        assertEquals(PresetParse.Invalid("json"), Studio.parsePreset("{nope"))
        assertEquals(PresetParse.Invalid("shape"), Studio.parsePreset("[1]"))
        assertEquals(PresetParse.Invalid("name"), Studio.parsePreset("""{"name":"  "}"""))
        assertEquals(PresetParse.Invalid("shape"), Studio.parsePreset("""{"name":"x","tools":"all"}"""))
        assertEquals(PresetParse.Invalid("size"), Studio.parsePreset("x".repeat(Studio.PRESET_MAX_BYTES + 1)))
        val ok = Studio.parsePreset("""{"name":"Garden","tools":null,"owner":"someone","id":"a1","instructions":"Hi"}""")
        assertIs<PresetParse.Ok>(ok)
        assertEquals("Garden", ok.name)
        // owner, id… are never sent: only the preset keys
        assertEquals(setOf("name", "tools", "instructions"), ok.preset.keys)
        assertEquals(JsonNull, ok.preset["tools"])
    }

    @Test fun exportFileNames() {
        assertEquals("eri-chef.agent.json", Studio.exportFileName("ERI Chef"))
        assertEquals("caffe-te.agent.json", Studio.exportFileName("Caffè & tè!"))
        assertEquals("agent.agent.json", Studio.exportFileName("🤖"))
        assertTrue(Studio.exportText(buildJsonObject { put("name", JsonPrimitive("G")) }).endsWith("}\n"))
    }

    @Test fun templatesFillTheForm() {
        val t = AgentTemplate("research", emoji = "🔎", name = "Researcher", description = "Searches",
            instructions = "You are {name}.", starters = listOf("Find X"), tools = listOf("web_search"))
        val fresh = Studio.formOf(t)
        assertEquals("Researcher", fresh.name)
        assertEquals("You are Researcher.", fresh.instructions)
        assertEquals(ToolsMode.CUSTOM, fresh.toolsMode)
        assertEquals(setOf("web_search"), fresh.tools)
        // a named form keeps its name, description and starters; the instructions are replaced
        val mine = Studio.applyTemplate(AgentForm(name = "Bee", description = "Mine", starters = "Hi", instructions = "old"), t)
        assertEquals("You are Bee.", mine.instructions)
        assertEquals("Mine", mine.description)
        assertEquals("Hi", mine.starters)
        // a template without tools leaves them as they are, the writer wants none
        val noTools = Studio.applyTemplate(AgentForm(name = "x", toolsMode = ToolsMode.ALL), t.copy(tools = emptyList()))
        assertEquals(ToolsMode.ALL, noTools.toolsMode)
        val writer = Studio.applyTemplate(AgentForm(name = "x"), t.copy(id = "writer", tools = emptyList()))
        assertEquals(ToolsMode.NONE, writer.toolsMode)
    }

    @Test fun aServerDraftBecomesAPrivateForm() {
        val f = Studio.formOf(AgentPreset(name = "GitHub", emoji = "🐙", tools = listOf("mcp__github__*", "ask_user"),
            starters = listOf("a", "b"), instructions = "You are GitHub", visibility = "everyone"))
        assertEquals(ToolsMode.CUSTOM, f.toolsMode)
        assertEquals("a\nb", f.starters)
        assertEquals(AgentForm.PRIVATE, f.visibility)
        assertEquals(ToolsMode.ALL, Studio.formOf(AgentPreset(name = "x", tools = null)).toolsMode)
    }

    @Test fun studioListsAndAgentsUsingASource() {
        val agents = listOf(
            ChatAgent("1", name = "zed", tools = listOf("oapi__chef__*")),
            ChatAgent("2", name = "Alpha", shared = true, editable = true, tools = listOf("mcp__chef__x")),
            ChatAgent("3", name = "Pub", shared = true, editable = false, tools = null),
            ChatAgent("4", name = "Gone", archived = true),
        )
        val l = Studio.lists(agents)
        assertEquals(listOf("1"), l.mine.map { it.id })
        assertEquals(listOf("2"), l.shared.map { it.id })
        assertEquals(listOf("3"), l.others.map { it.id })
        assertEquals(listOf("1"), Studio.agentsUsing(agents, "chef", "openapi").map { it.id })
        assertEquals(listOf("2"), Studio.agentsUsing(agents, "chef", "mcp").map { it.id })
        assertEquals(listOf("chef", "health"), Studio.serversNeeded(listOf("oapi__chef__*", "oapi__chef__x", "mcp__health__y", "web_search")))
    }

    @Test fun sourceStatesAndTemplates() {
        val ok = McpServer("s", enabled = true, toolsFetchedAt = 1.0, toolsAvailable = 3)
        assertEquals(SourceState.OK, Studio.sourceState(ok))
        assertEquals(SourceState.OFF, Studio.sourceState(ok.copy(enabled = false)))
        assertEquals(SourceState.ERROR, Studio.sourceState(ok.copy(lastError = "boom")))
        assertEquals(SourceState.PENDING, Studio.sourceState(ok.copy(toolsFetchedAt = null)))
        assertEquals(SourceState.NO_TOOLS, Studio.sourceState(ok.copy(toolsAvailable = 0)))

        val ts = listOf(McpTemplate("gh", group = "remote"), McpTemplate("chef", group = "eri"), McpTemplate("x", group = "new"))
        assertEquals(listOf("eri", "remote", "new"), Studio.groupTemplates(ts, listOf("eri", "home", "remote")).map { it.first })

        val t = McpTemplate("paperless", fields = listOf(
            McpTemplateField("url", kind = "url", required = true, default = "http://paperless:8000"),
            McpTemplateField("token", kind = "secret", required = true),
            McpTemplateField("note", kind = "text"),
        ))
        val (values, missing) = Studio.templateValues(t, mapOf("token" to "  ", "note" to " hi "))
        assertEquals(mapOf("url" to "http://paperless:8000", "note" to "hi"), values)
        assertEquals(listOf("token"), missing)
    }
}

class FakeStudio : StudioSource {
    var templates = AgentTemplates(presets = listOf(AgentPresetCard("eri-chef", name = "ERI Chef")))
    var catalog = HubCatalog()
    var integrations = Integrations(version = 1, webBase = null, items = emptyList(), errors = emptyList())
    val installed = mutableListOf<String>()
    val imported = mutableListOf<JsonObject>()
    val written = mutableListOf<InstructionsRequest>()
    val installedLang = mutableListOf<String?>()
    var draft = McpAgentDraft(agent = AgentPreset(name = "GitHub", tools = listOf("mcp__github__*")))
    var fail = false

    override suspend fun templates(lang: String) = templates
    override suspend fun hubCatalog(lang: String) = catalog
    override suspend fun integrations() = integrations
    override suspend fun installPreset(id: String, lang: String?): ChatAgent {
        installedLang += lang
        if (fail) throw BrainApiException(409, "agents.preset_installed", "already installed")
        installed += id
        templates = templates.copy(presets = templates.presets.map { if (it.id == id) it.copy(installedId = "a-$id") else it })
        return ChatAgent("a-$id", name = id)
    }
    override suspend fun importPreset(preset: JsonObject, lang: String?): ChatAgent { imported += preset; return ChatAgent("imp", name = "Imported") }
    override suspend fun export(id: String) = buildJsonObject { put("name", JsonPrimitive("Garden")); put("tools", JsonNull) }
    override suspend fun versions(id: String) = listOf(AgentVersion(2), AgentVersion(1))
    override suspend fun restoreVersion(id: String, n: Int) = ChatAgent(id, name = "v$n")
    override suspend fun writeInstructions(req: InstructionsRequest): String { written += req; return "You are ${req.name}." }
    override suspend fun agentDraft(serverId: String, lang: String) = draft
}

@OptIn(ExperimentalCoroutinesApi::class)
class StudioViewModelTest {
    private val source = FakeStudio()

    @BeforeTest fun setUp() { Dispatchers.setMain(UnconfinedTestDispatcher()) }
    @AfterTest fun tearDown() { Dispatchers.resetMain() }

    private fun vm() = StudioViewModel(source, describe = { it.message ?: "error" })

    @Test fun installImportExportAndRestore() = runTest {
        val v = vm()
        v.loadTemplates("it")
        assertEquals("eri-chef", v.state.value.templates?.presets?.single()?.id)
        var got: ChatAgent? = null
        v.install("eri-chef", "it") { got = it }
        assertEquals("a-eri-chef", got?.id)
        // installed in the Studio's language (SPEC §17.8)
        assertEquals(listOf<String?>("it"), source.installedLang)
        // the shelf now knows it is installed
        assertEquals("a-eri-chef", v.state.value.templates?.presets?.single()?.installedId)

        var invalid: String? = null
        v.import("{bad", onInvalid = { invalid = it }) { }
        assertEquals("json", invalid)
        assertTrue(source.imported.isEmpty())
        v.import("""{"name":"Garden","owner":"x"}""", onInvalid = { invalid = it }) { got = it }
        assertEquals(setOf("name"), source.imported.single().keys)
        assertEquals("imp", got?.id)

        var file: Pair<String, String>? = null
        v.export(ChatAgent("a1", name = "My Garden")) { n, t -> file = n to t }
        assertEquals("my-garden.agent.json", file?.first)
        assertTrue(file!!.second.contains("\"tools\": null"))

        v.loadVersions("a1")
        assertEquals(listOf(2, 1), v.state.value.versions?.map { it.n })
        v.restore("a1", 1) { got = it }
        assertEquals("v1", got?.name)
        assertNull(v.state.value.versions)
        assertFalse(v.state.value.busy)
    }

    @Test fun writerGetsOnlyWhatWasTyped() = runTest {
        val v = vm()
        var text: String? = null
        v.write(AgentForm(name = "Bee", toolsMode = ToolsMode.CUSTOM, tools = setOf("web_search"), starters = "\n a \n"), "en") { text = it }
        assertEquals("You are Bee.", text)
        val req = source.written.single()
        assertNull(req.description)
        assertNull(req.instructions)
        assertEquals(listOf("web_search"), req.tools)
        assertEquals(listOf("a"), req.starters)
        assertNull(StudioViewModel.writerRequest(AgentForm(name = "x"), "en").tools)
        assertEquals(emptyList(), StudioViewModel.writerRequest(AgentForm(name = "x", toolsMode = ToolsMode.NONE), "en").tools)
        assertFalse(v.state.value.writing)
    }

    @Test fun agentFromAServer() = runTest {
        val v = vm()
        var target: DraftTarget? = null
        v.agentFromServer("s1", "en", find = { null }) { target = it }
        val form = assertIs<DraftTarget.Form>(target).form
        assertEquals("GitHub", form.name)
        assertEquals(ToolsMode.CUSTOM, form.toolsMode)

        // ERI's own server: its packaged preset is installed …
        source.draft = McpAgentDraft(preset = "eri-chef", agent = AgentPreset(name = "ERI Chef"))
        v.agentFromServer("s2", "en", find = { null }) { target = it }
        val first = assertIs<DraftTarget.Agent>(target)
        assertTrue(first.installed)
        assertEquals(listOf("eri-chef"), source.installed)
        // … and opened the next time
        v.agentFromServer("s2", "en", find = { id -> ChatAgent(id, name = "ERI Chef") }) { target = it }
        val again = assertIs<DraftTarget.Agent>(target)
        assertFalse(again.installed)
        assertEquals("a-eri-chef", again.agent?.id)
        assertEquals(listOf("eri-chef"), source.installed)
    }

    @Test fun errorsBecomeNotices() = runTest {
        val v = vm()
        val notices = mutableListOf<String>()
        val job = launch(UnconfinedTestDispatcher(testScheduler)) { v.notices.collect { notices += it } }
        source.fail = true
        v.install("eri-chef", "it") { }
        assertEquals(listOf("already installed"), notices)
        assertFalse(v.state.value.busy)
        job.cancel()
    }
}
