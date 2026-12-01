// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.agents.RosterViewModel
import io.github.enricof64.eri.chat.data.AgentSource
import io.github.enricof64.eri.shared.history.AgentCatalogue
import io.github.enricof64.eri.shared.history.AgentRosterEntry
import io.github.enricof64.eri.shared.history.AgentWrite
import io.github.enricof64.eri.shared.history.ChatAgent
import io.github.enricof64.eri.shared.history.RosterPending
import io.github.enricof64.eri.shared.net.BrainApiException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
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

// SPEC §425. Fictional data only.

private class FakeRoster : AgentSource {
    var rows = listOf<AgentRosterEntry>()
    var fail = false
    var homeFor: String? = "c-new"
    val homes = mutableListOf<String>()

    override suspend fun roster(): List<AgentRosterEntry> {
        if (fail) throw BrainApiException(404, "agents.roster_off", "off")
        return rows
    }
    override suspend fun openHome(id: String): String? { homes += id; return homeFor }

    override suspend fun list(): List<ChatAgent> = emptyList()
    override suspend fun catalogue() = AgentCatalogue()
    override suspend fun create(body: AgentWrite): ChatAgent = error("unused")
    override suspend fun update(id: String, body: AgentWrite): ChatAgent = error("unused")
    override suspend fun delete(id: String) {}
    override suspend fun setHidden(id: String, hidden: Boolean): ChatAgent = error("unused")
    override suspend fun markUsed(id: String): ChatAgent = error("unused")
    override suspend fun duplicate(id: String, name: String?): ChatAgent = error("unused")
}

@OptIn(ExperimentalCoroutinesApi::class)
class RosterViewModelTest {
    private val source = FakeRoster()

    @BeforeTest fun setUp() { Dispatchers.setMain(UnconfinedTestDispatcher()) }
    @AfterTest fun tearDown() { Dispatchers.resetMain() }

    private fun vm() = RosterViewModel(source, describe = { it.message ?: "error" })

    @Test fun loadsSortedWithWhatNeedsALookFirst() = runTest {
        source.rows = listOf(
            AgentRosterEntry(id = "1", name = "Idle one", state = "idle"),
            AgentRosterEntry(id = "2", name = "Waiter", state = "waiting_for_you", pending = RosterPending(proposals = 2)),
            AgentRosterEntry(id = "3", name = "Worker", state = "working"),
        )
        val v = vm()
        v.refresh()
        assertEquals(listOf("3", "2", "1"), v.state.value.entries.map { it.id })
        assertEquals(1, v.state.value.waiting)
        assertEquals("2", v.state.value.find("2")?.id)
        assertNull(v.state.value.find("nope"))
        assertTrue(!v.state.value.loading && v.state.value.error == null)
    }

    @Test fun aFailureIsAnErrorTextNotACrash() = runTest {
        source.fail = true
        val v = vm()
        v.refresh()
        assertEquals("off", v.state.value.error)
        assertTrue(v.state.value.entries.isEmpty() && !v.state.value.loading)
    }

    @Test fun theKnownHomeOpensWithoutACall() = runTest {
        val v = vm()
        var got: String? = null
        v.openHome(AgentRosterEntry(id = "a", homeConversation = "c-1")) { got = it }
        assertEquals("c-1", got)
        assertTrue(source.homes.isEmpty())
    }

    @Test fun aMissingHomeIsAskedOfTheServer() = runTest {
        val v = vm()
        var got: String? = null
        v.openHome(AgentRosterEntry(id = "a")) { got = it }
        assertEquals("c-new", got)
        assertEquals(listOf("a"), source.homes)
    }

    @Test fun aServerWithoutAHomeLeavesTheCallbackAlone() = runTest {
        val v = vm()
        source.homeFor = null
        var got: String? = null
        v.openHome(AgentRosterEntry(id = "a")) { got = it }
        assertNull(got)
    }
}
