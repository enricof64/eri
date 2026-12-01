// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.history.AgentFilter
import io.github.enricof64.eri.shared.history.AgentsSegment
import io.github.enricof64.eri.shared.history.ChatAgent
import io.github.enricof64.eri.shared.history.HistoryConversation
import io.github.enricof64.eri.shared.history.KeyValueAgentFilterStore
import io.github.enricof64.eri.shared.history.MemoryAgentFilterStore
import io.github.enricof64.eri.shared.profile.KeyValueStorage
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

class AgentFilterTest {
    private val chef = ChatAgent(id = "ag_chef", name = "Chef", emoji = "🍳", color = "#f4b860")
    private val posta = ChatAgent(id = "ag_posta", name = "Posta")
    private val old = ChatAgent(id = "ag_old", name = "Vecchio", archived = true)
    private val hidden = ChatAgent(id = "ag_hid", name = "Nascosto", hidden = true)
    private fun conv(agent: String?) = HistoryConversation(id = "c", agentId = agent)

    @Test fun agentChatIsOneBoundToANonBlankAgent() {
        assertTrue(AgentFilter.isAgentChat(conv("ag_chef")))
        assertFalse(AgentFilter.isAgentChat(conv(null)))
        assertFalse(AgentFilter.isAgentChat(conv("")))
        assertFalse(AgentFilter.isAgentChat(conv("  ")))
        // the same rule as the Agents segment: it lists exactly the chats that match one of the roster's ids
        val ids = AgentsSegment.ids(listOf(chef, posta))
        for (a in listOf("ag_chef", "ag_posta", null, "")) assertEquals(AgentFilter.isAgentChat(conv(a)), AgentFilter.matches(conv(a), ids))
    }

    @Test fun paramIsCommaSeparatedOrAbsent() {
        assertNull(AgentFilter.param(emptySet()))
        assertEquals("ag_chef,none", AgentFilter.param(linkedSetOf("ag_chef", AgentFilter.ASSISTANT)))
    }

    @Test fun optionsListTheAssistantFirstAndHideArchivedAndHiddenUnlessSelected() {
        val all = listOf(posta, old, chef, hidden)
        val plain = AgentFilter.options(all, emptySet(), "ERI")
        assertEquals(listOf("none", "ag_chef", "ag_posta"), plain.map { it.id })
        assertEquals("ERI", plain.first().name)
        val withOld = AgentFilter.options(all, setOf("ag_old"), "ERI")
        assertEquals(listOf("none", "ag_chef", "ag_posta", "ag_old"), withOld.map { it.id })
        assertTrue(withOld.last().archived)
        assertEquals("🍳", plain[1].glyph)
        assertEquals("P", plain[2].glyph)
    }

    @Test fun toggleKeepsThePickingOrder() {
        var s = emptySet<String>()
        s = AgentFilter.toggle(s, "b"); s = AgentFilter.toggle(s, "a"); s = AgentFilter.toggle(s, "c")
        assertEquals(listOf("b", "a", "c"), s.toList())
        assertEquals(listOf("b", "c"), AgentFilter.toggle(s, "a").toList())
        assertEquals(s, AgentFilter.toggle(s, ""))
    }

    @Test fun matchesTheAgentOrTheAssistant() {
        assertTrue(AgentFilter.matches(conv(null), emptySet()))
        assertTrue(AgentFilter.matches(conv("ag_chef"), setOf("ag_chef", "ag_posta")))
        assertFalse(AgentFilter.matches(conv("ag_chef"), setOf("ag_posta")))
        assertFalse(AgentFilter.matches(conv(null), setOf("ag_posta")))
        assertTrue(AgentFilter.matches(conv(null), setOf(AgentFilter.ASSISTANT)))
        assertTrue(AgentFilter.matches(conv(""), setOf(AgentFilter.ASSISTANT)))
        assertFalse(AgentFilter.matches(conv("ag_chef"), setOf(AgentFilter.ASSISTANT)))
    }

    @Test fun namesAndEmptyKind() {
        val opts = AgentFilter.options(listOf(chef), emptySet(), "ERI")
        assertEquals(listOf("Chef", "ERI", "ag_gone"), AgentFilter.names(linkedSetOf("ag_chef", "none", "ag_gone"), opts, "ERI"))
        assertEquals(AgentFilter.Empty.NONE, AgentFilter.emptyKind(emptySet(), true))
        assertEquals(AgentFilter.Empty.AGENTS, AgentFilter.emptyKind(setOf("a"), false))
        assertEquals(AgentFilter.Empty.AGENTS_AND_SEARCH, AgentFilter.emptyKind(setOf("a"), true))
    }

    private class Mem : KeyValueStorage {
        val m = HashMap<String, String>()
        override fun getString(key: String) = m[key]
        override fun putString(key: String, value: String?) { if (value == null) m.remove(key) else m[key] = value }
    }

    @Test fun theSelectionSurvivesInStorageAndClearsIt() {
        val mem = Mem()
        KeyValueAgentFilterStore(mem).save(linkedSetOf("ag_chef", "none"))
        assertEquals(listOf("ag_chef", "none"), KeyValueAgentFilterStore(mem).load().toList())
        KeyValueAgentFilterStore(mem).save(emptySet())
        assertTrue(mem.m.isEmpty())
        assertEquals(emptySet(), KeyValueAgentFilterStore(mem).load())
        mem.m["eri.chat.agent_filter"] = "\n  \n" + "x".repeat(80) + "\nok"
        assertEquals(listOf("ok"), KeyValueAgentFilterStore(mem).load().toList())
        assertEquals(setOf("a"), MemoryAgentFilterStore(setOf("a")).load())
    }
}
