package io.github.enricof64.eri.chatui.panel

import io.github.enricof64.eri.shared.history.AgentRosterEntry
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals

/** SPEC §425: the Agents page shows the roster only when the backend has one; a flag off or a failure leaves it as before. */
class RosterPanelTest {
    private class Off : PanelBackend by FixturePanelBackend() {
        override suspend fun roster(): List<AgentRosterEntry>? = null
    }

    private class Failing : PanelBackend by FixturePanelBackend() {
        override suspend fun roster(): List<AgentRosterEntry>? = error("server unreachable")
    }

    @Test fun theRosterIsThereWhenTheBackendHasOne() = runTest {
        val rows = FixturePanelBackend().rosterOrEmpty()
        assertEquals(listOf("a-chef", "a-coach"), rows.map { it.id })
    }

    @Test fun aServerWithTheRosterOffGivesNothing() = runTest {
        assertEquals(emptyList(), Off().rosterOrEmpty())
    }

    @Test fun anUnreachableServerGivesNothingInsteadOfBreakingThePage() = runTest {
        assertEquals(emptyList(), Failing().rosterOrEmpty())
    }
}
