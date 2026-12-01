// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.proposals

import io.github.enricof64.eri.chatui.code.ApprovalGate
import io.github.enricof64.eri.shared.history.AgentProposal
import io.github.enricof64.eri.shared.history.ProposalFailure
import io.github.enricof64.eri.shared.net.BrainApiException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.runTest
import kotlin.test.AfterTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

/** SPEC §423: the proposals inbox of the apps: nothing decides locally, every refusal of the server is worded precisely. */
@OptIn(ExperimentalCoroutinesApi::class)
class ProposalsModelTest {
    private val job = SupervisorJob()
    @AfterTest fun stop() { job.cancel() }

    private fun p(id: String, status: String = "pending") = AgentProposal(id = id, agentId = "a", agentName = "Coach", label = "L$id", status = status)

    private class Src(var rows: List<AgentProposal>) : ProposalsSource {
        var error: Throwable? = null
        val decided = mutableListOf<Pair<String, Boolean>>()
        override suspend fun pending() = rows
        override suspend fun decide(id: String, approve: Boolean): AgentProposal {
            error?.let { throw it }
            decided += id to approve
            return rows.first { it.id == id }.copy(status = if (approve) "executed" else "rejected")
        }
    }

    private fun TestScope.model(src: ProposalsSource, gate: ApprovalGate? = null) =
        ProposalsModel(src, CoroutineScope(StandardTestDispatcher(testScheduler) + job), gate)

    @Test fun loadsAndApprovesAndTheRowShowsItsNewStatus() = runTest {
        val src = Src(listOf(p("1"), p("2")))
        val m = model(src)
        m.refresh(); advanceUntilIdle()
        assertEquals(2, m.state.value.rows.size)
        m.decide("1", true); advanceUntilIdle()
        assertEquals(listOf("1" to true), src.decided)
        assertEquals("executed", m.state.value.rows.first { it.id == "1" }.status)
        assertTrue(m.state.value.busy.isEmpty())
    }

    @Test fun anAlreadyDecidedProposalSaysSoAndRefreshes() = runTest {
        val src = Src(listOf(p("1")))
        val m = model(src)
        m.refresh(); advanceUntilIdle()
        src.error = BrainApiException(409, "agents.proposal_decided", "already")
        src.rows = emptyList()                              // somebody else decided it: it is gone from the pending list
        m.decide("1", true); advanceUntilIdle()
        assertTrue(m.state.value.rows.isEmpty())            // refreshed
        assertEquals(ProposalFailure.AlreadyDecided, m.state.value.notice)   // and the person is told why the card went
    }

    @Test fun aProposalThatIsGoneSaysSoAndTheNoticeClearsOnTheNextDecision() = runTest {
        val src = Src(listOf(p("1"), p("2")))
        val m = model(src)
        m.refresh(); advanceUntilIdle()
        src.error = BrainApiException(404, "agents.proposal_not_found", "gone")
        src.rows = listOf(p("2"))
        m.decide("1", true); advanceUntilIdle()
        assertEquals(ProposalFailure.Gone, m.state.value.notice)
        src.error = null
        m.decide("2", false); advanceUntilIdle()
        assertEquals(null, m.state.value.notice)
    }

    @Test fun aWeakTokenIsToldItIsTheOwnersAppOrWebLoginOnly() = runTest {
        val src = Src(listOf(p("1")))
        val m = model(src)
        m.refresh(); advanceUntilIdle()
        src.error = BrainApiException(403, "agents.proposal_forbidden", "x")
        m.decide("1", true); advanceUntilIdle()
        assertEquals(ProposalFailure.OnlyOwner, m.state.value.failures["1"])
        assertEquals(1, m.state.value.rows.size)             // not refreshed away: the person can still see it
    }

    @Test fun anUnreachableServerIsOfflineAndNothingChanged() = runTest {
        val src = Src(listOf(p("1")))
        val m = model(src)
        m.refresh(); advanceUntilIdle()
        src.error = BrainApiException(0, "network", "down")
        m.decide("1", false); advanceUntilIdle()
        assertEquals(ProposalFailure.Offline, m.state.value.failures["1"])
        assertEquals("pending", m.state.value.rows[0].status)
    }

    @Test fun approveWaitsForTheUnlockAndRejectNeverAsks() = runTest {
        val src = Src(listOf(p("1"), p("2")))
        var asked = 0
        val m = model(src, object : ApprovalGate { override suspend fun unlock(title: String): Boolean? { asked++; return false } })
        m.refresh(); advanceUntilIdle()
        m.decide("1", true); advanceUntilIdle()
        assertEquals(1, asked)
        assertEquals(ProposalFailure.NotUnlocked, m.state.value.failures["1"])
        assertTrue(src.decided.isEmpty())                     // not unlocked: nothing was sent
        m.decide("2", false); advanceUntilIdle()
        assertEquals(1, asked)
        assertEquals(listOf("2" to false), src.decided)
    }

    @Test fun aPhoneWithoutALockCannotApproveHere() = runTest {
        val src = Src(listOf(p("1")))
        val m = model(src, object : ApprovalGate { override suspend fun unlock(title: String): Boolean? = null })
        m.refresh(); advanceUntilIdle()
        m.decide("1", true); advanceUntilIdle()
        assertEquals(ProposalFailure.NoLock, m.state.value.failures["1"])
        assertTrue(src.decided.isEmpty())
    }

    @Test fun aFailedReadKeepsTheListAndSaysSo() = runTest {
        val src = object : ProposalsSource {
            var fail = false
            override suspend fun pending(): List<AgentProposal> = if (fail) throw BrainApiException(0, "network", "down") else listOf(p("1"))
            override suspend fun decide(id: String, approve: Boolean) = p(id)
        }
        val m = model(src)
        m.refresh(); advanceUntilIdle()
        src.fail = true
        m.refresh(); advanceUntilIdle()
        assertTrue(m.state.value.loadFailed)
        assertTrue(m.state.value.offline)
        assertEquals(1, m.state.value.rows.size)             // «could not load» is never «nothing waiting»
    }

    @Test fun anUnknownStateCannotBeDecided() = runTest {
        val src = Src(listOf(p("1", "something-new")))
        val m = model(src)
        m.refresh(); advanceUntilIdle()
        m.decide("1", true); advanceUntilIdle()
        assertTrue(src.decided.isEmpty())
    }
}
