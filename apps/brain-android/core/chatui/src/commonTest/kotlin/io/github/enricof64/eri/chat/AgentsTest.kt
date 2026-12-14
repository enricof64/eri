// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.agents.AgentForm
import io.github.enricof64.eri.chat.agents.AgentsViewModel
import io.github.enricof64.eri.chat.agents.ToolsMode
import io.github.enricof64.eri.chat.data.AgentSource
import io.github.enricof64.eri.shared.history.AgentCatalogue
import io.github.enricof64.eri.shared.history.AgentKnowledge
import io.github.enricof64.eri.shared.history.AgentModel
import io.github.enricof64.eri.shared.history.AgentTool
import io.github.enricof64.eri.shared.history.AgentWrite
import io.github.enricof64.eri.shared.history.ChatAgent
import io.github.enricof64.eri.shared.net.BrainApiException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.launch
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import kotlin.test.AfterTest
import kotlin.test.BeforeTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

// Fictional data only.

class FakeAgents : AgentSource {
    val agents = linkedMapOf<String, ChatAgent>()
    val writes = mutableListOf<AgentWrite>()
    var fail = false
    private var next = 0

    override suspend fun list(): List<ChatAgent> { if (fail) throw BrainApiException(0, "network", "offline"); return agents.values.toList() }
    var autonomy = io.github.enricof64.eri.shared.history.AgentAutonomyCaps()
    var catalogueFails = false
    var catalogueCalls = 0
    override suspend fun catalogue(): AgentCatalogue {
        catalogueCalls++
        if (catalogueFails) throw BrainApiException(0, "network", "offline")
        return AgentCatalogue(listOf(AgentTool("web_search")), listOf(AgentModel("m-fast", "fast")), autonomy)
    }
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

class AgentFormTest {
    @Test fun peopleNeedsSomeoneAndSendsTheSortedChosenOnes() {
        val f = AgentForm(name = "x", visibility = AgentForm.PEOPLE)
        assertTrue(!f.valid)
        val g = f.copy(sharedWith = setOf("carol", "anna"), shareHousehold = setOf("radarr"))
        assertTrue(g.valid)
        val w = g.toWrite()
        assertEquals("people", w.visibility)
        assertEquals(listOf("anna", "carol"), w.sharedWith)
        assertEquals(listOf("radarr"), w.shareHousehold)
        val p = g.copy(visibility = AgentForm.PRIVATE).toWrite()
        assertEquals(emptyList(), p.sharedWith)
        assertEquals(emptyList(), p.shareHousehold)
    }

    @Test fun toolModesBecomeNullEmptyOrTheList() {
        val f = AgentForm(name = " Garden ", tools = setOf("web_search"))
        assertNull(f.copy(toolsMode = ToolsMode.ALL).toWrite().tools)
        assertEquals(emptyList(), f.copy(toolsMode = ToolsMode.NONE).toWrite().tools)
        assertEquals(listOf("web_search"), f.copy(toolsMode = ToolsMode.CUSTOM).toWrite().tools)
        assertEquals("Garden", f.toWrite().name)
    }

    @Test fun linesBecomeStartersAndKnowledge() {
        val w = AgentForm(name = "x", starters = "a\n\n b \n", knowledge = "/Garden\nd1\n", color = "red", emoji = " ").toWrite()
        assertEquals(listOf("a", "b"), w.starters)
        assertEquals(listOf(AgentKnowledge(type = "nextcloud", path = "/Garden"), AgentKnowledge(type = "document", id = "d1")), w.knowledge)
        assertNull(w.color)
        assertNull(w.emoji)
        assertEquals(8, AgentForm(name = "x", starters = "s\n".repeat(20)).toWrite().starters.size)
    }

    @Test fun roundTripFromAnAgent() {
        val a = ChatAgent("a1", name = "Garden", emoji = "🌱", color = "#228833", tools = listOf("web_*"),
            starters = listOf("When?"), knowledge = listOf(AgentKnowledge(type = "nextcloud", path = "/Garden")), visibility = "everyone")
        val f = AgentForm.of(a)
        assertEquals(ToolsMode.CUSTOM, f.toolsMode)
        val w = f.toWrite()
        assertEquals(a.tools, w.tools)
        assertEquals(a.starters, w.starters)
        assertEquals(a.knowledge, w.knowledge)
        assertEquals("everyone", w.visibility)
        assertEquals(ToolsMode.ALL, AgentForm.of(ChatAgent("b", tools = null)).toolsMode)
        assertEquals(ToolsMode.NONE, AgentForm.of(ChatAgent("b", tools = emptyList())).toolsMode)
    }

    @Test fun glyphAndPickerOrder() {
        assertEquals("B", AgentForm.glyph(ChatAgent("x", name = "bob")))
        assertEquals("🎬", AgentForm.glyph(ChatAgent("x", name = "x", emoji = "🎬")))
        val order = AgentForm.pickerOrder(listOf(
            ChatAgent("1", name = "Zeta"),
            ChatAgent("2", name = "Alpha", shared = true, editable = false),
            ChatAgent("3", name = "Beta", shared = true, editable = true),
            ChatAgent("4", name = "Old", archived = true),
        ))
        assertEquals(listOf("1", "3", "2"), order.map { it.id })
    }
}

@OptIn(ExperimentalCoroutinesApi::class)
class AgentsViewModelTest {
    private val source = FakeAgents()

    @BeforeTest fun setUp() { Dispatchers.setMain(UnconfinedTestDispatcher()) }
    @AfterTest fun tearDown() { Dispatchers.resetMain() }

    private fun vm() = AgentsViewModel(source, describe = { it.message ?: "error" })

    @Test fun loadsCreatesUpdatesAndDeletes() = runTest {
        source.agents["x"] = ChatAgent("x", name = "Existing")
        val v = vm()
        assertEquals(listOf("Existing"), v.state.value.agents.map { it.name })
        var saved: ChatAgent? = null
        v.save(null, AgentForm(name = "Garden", toolsMode = ToolsMode.NONE)) { saved = it }
        assertEquals("Garden", saved?.name)
        assertEquals(emptyList(), source.writes.single().tools)
        assertEquals(listOf("Existing", "Garden"), v.state.value.agents.map { it.name })
        v.save(saved, AgentForm(name = "Garden 2"))
        assertTrue(v.state.value.agents.any { it.name == "Garden 2" })
        v.delete(v.find(saved!!.id)!!)
        assertEquals(listOf("Existing"), v.state.value.agents.map { it.name })
        v.loadCatalogue()
        assertEquals("web_search", v.state.value.catalogue?.tools?.single()?.name)
    }

    @Test fun invalidFormsAreNotSentAndErrorsBecomeNotices() = runTest {
        val v = vm()
        v.save(null, AgentForm(name = "  "))
        assertTrue(source.writes.isEmpty())
        source.fail = true
        val notices = mutableListOf<String>()
        val job = launch(UnconfinedTestDispatcher(testScheduler)) { v.notices.collect { notices += it } }
        v.save(null, AgentForm(name = "x"))
        assertEquals(listOf("unknown tool"), notices)
        v.refresh()
        assertEquals("offline", v.state.value.error)
        job.cancel()
    }
}
