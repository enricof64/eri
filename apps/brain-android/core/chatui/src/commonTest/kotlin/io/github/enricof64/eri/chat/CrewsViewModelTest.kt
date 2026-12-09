// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.agents.CrewsViewModel
import io.github.enricof64.eri.chat.data.CrewSource
import io.github.enricof64.eri.shared.crews.Crew
import io.github.enricof64.eri.shared.crews.CrewGate
import io.github.enricof64.eri.shared.crews.CrewJob
import io.github.enricof64.eri.shared.crews.CrewMemberState
import io.github.enricof64.eri.shared.crews.CrewProgress
import io.github.enricof64.eri.shared.crews.CrewRun
import io.github.enricof64.eri.shared.crews.CrewSlot
import io.github.enricof64.eri.shared.net.BrainApiException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import kotlin.test.AfterTest
import kotlin.test.BeforeTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue
import kotlin.time.Duration.Companion.seconds

// SPEC §854. Fictional data only.

private class FakeCrews : CrewSource {
    var crews = listOf(Crew(id = "cr_1", name = "Coding", slots = listOf(CrewSlot("planner"), CrewSlot("writer", "coding"))))
    var offError = false
    var run = CrewRun(job = CrewJob("running"))
    val gates = mutableListOf<List<Any>>()
    val messages = mutableListOf<Pair<String, String>>()
    var gateError: BrainApiException? = null

    override suspend fun list(): List<Crew> { if (offError) throw BrainApiException(404, "crews.off", "off"); return crews }
    override suspend fun run(crewId: String, goal: String) = "0123456789ab"
    override suspend fun runView(job: String) = run
    override suspend fun gate(job: String, slot: String, since: Double, approve: Boolean, comment: String) {
        gates += listOf(slot, since, approve, comment)
        gateError?.let { throw it }
    }
    override suspend fun message(job: String, slot: String, text: String): String { messages += slot to text; return "reply:$text" }
    override suspend fun confirmAuto(crewId: String) = crews.first().copy(autoConfirm = io.github.enricof64.eri.shared.crews.CrewAutoConfirm(true, true))
}

@OptIn(ExperimentalCoroutinesApi::class)
class CrewsViewModelTest {
    private val source = FakeCrews()
    private val limit = 10.seconds

    @BeforeTest fun setUp() { Dispatchers.setMain(UnconfinedTestDispatcher()) }
    @AfterTest fun tearDown() { Dispatchers.resetMain() }

    private fun vm() = CrewsViewModel(source, describe = { it.message ?: "error" }, pollMs = 1)

    /** A run keeps polling until it is over or the page is left: the test leaves the page, so virtual time can end. */
    private suspend fun CrewsViewModel.within(block: suspend CrewsViewModel.() -> Unit) {
        try { block() } finally { back() }
    }

    @Test fun listsAndAnOffServerIsAnErrorTextNotACrash() = runTest(timeout = limit) {
        val v = vm()
        v.refresh()
        assertEquals("Coding", v.state.value.crews.single().name)
        source.offError = true
        v.refresh()
        assertEquals("off", v.state.value.error)
    }

    @Test fun startingARunWatchesItAndStopsWhenItIsOver() = runTest(timeout = limit) {
        val v = vm()
        v.within {
            refresh(); open("cr_1"); start("add a file")
            assertEquals("0123456789ab", state.value.job)
            assertEquals("running", state.value.run?.job?.status)
            source.run = CrewRun(job = CrewJob("done", result = "all done"))
            delay(20)
            assertEquals("done", state.value.run?.job?.status)
            start("   ")                                              // an empty goal starts nothing
            assertEquals("0123456789ab", state.value.job)
        }
        assertNull(v.state.value.openId); assertNull(v.state.value.run)
    }

    @Test fun theGateAnswerNamesTheMemberAndTheMomentShownInTheView() = runTest(timeout = limit) {
        vm().within {
            refresh(); open("cr_1"); start("x")
            source.run = CrewRun(job = CrewJob("running"), gateOpen = true, progress = CrewProgress(
                slots = mapOf("writer" to CrewMemberState("awaiting_human")), gate = CrewGate("writer", "diff", 1700000000.5)))
            delay(20)
            decide(approve = false, comment = " add a test ")
            assertEquals(listOf<Any>("writer", 1700000000.5, false, "add a test"), source.gates.single())
        }
    }

    @Test fun aStaleAnswerIsANoticeAndTheViewIsReadAgain() = runTest(timeout = limit) {
        val seen = mutableListOf<String>()
        val v = vm()
        backgroundScope.launch(UnconfinedTestDispatcher(testScheduler)) { v.notices.collect { seen += it } }
        v.within {
            refresh(); open("cr_1"); start("x")
            source.run = CrewRun(job = CrewJob("running"), gateOpen = true, progress = CrewProgress(gate = CrewGate("writer", "d", 1.0)))
            delay(20)
            source.gateError = BrainApiException(409, "crews.gate_stale", "look again")
            decide(true, "")
            assertTrue(seen.contains("look again"))
            assertNotNull(state.value.run)
        }
    }

    @Test fun aDirectMessageShowsTheMembersReply() = runTest(timeout = limit) {
        vm().within {
            refresh(); open("cr_1"); start("x")
            message("planner", "use sqlite")
            assertEquals("planner" to "use sqlite", source.messages.single())
            assertEquals(listOf("use sqlite" to "reply:use sqlite"), state.value.replies["planner"])
            message("planner", " ")
            assertEquals(1, source.messages.size)
        }
    }

    @Test fun aLinkToARunOpensThatCrewAndWatchesThatJob() = runTest(timeout = limit) {
        vm().within {
            openRun("cr_1", "0123456789ab")
            assertEquals("cr_1", state.value.openId); assertEquals("0123456789ab", state.value.job)
            assertEquals("Coding", state.value.crews.single().name)
            assertEquals("running", state.value.run?.job?.status)
        }
    }

    @Test fun confirmingUpdatesTheCrew() = runTest(timeout = limit) {
        val v = vm()
        v.refresh(); v.open("cr_1")
        v.confirm()
        assertTrue(v.state.value.crews.single().autoConfirm.confirmed)
    }
}
