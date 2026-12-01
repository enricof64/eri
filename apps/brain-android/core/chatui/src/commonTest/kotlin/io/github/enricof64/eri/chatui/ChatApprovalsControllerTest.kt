// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui

import io.github.enricof64.eri.chat.conversation.ApprovalRow
import io.github.enricof64.eri.chatui.code.ApprovalGate
import io.github.enricof64.eri.shared.history.ChatPrefs
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.chat.conversation.onServer
import io.github.enricof64.eri.shared.model.ServerMessage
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
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** SPEC §312 on the shared controller (what iOS ERI Chat runs): events, the unlock once per batch, deny never gated, the pref. */
@OptIn(ExperimentalCoroutinesApi::class)
class ChatApprovalsControllerTest {
    private val job = SupervisorJob()
    private val TestScope.scope get() = CoroutineScope(StandardTestDispatcher(testScheduler) + job)
    @AfterTest fun stop() { job.cancel() }

    private class Gate(val answer: Boolean?) : ApprovalGate {
        var calls = 0
        override suspend fun unlock(title: String): Boolean? { calls++; return answer }
    }

    private class Backend(val prefs: ChatPrefs = ChatPrefs()) : ChatBackend by FixtureChatBackend(pieceDelayMs = 0) {
        override suspend fun chatPrefs() = prefs
    }

    private fun TestScope.controller(gate: ApprovalGate?, backend: ChatBackend = FixtureChatBackend(pieceDelayMs = 0)) = ChatHost(
        backend = backend, scope = scope, hello = { ClientMessage.Hello(deviceId = "d", appVersion = "1", lang = "en") },
        describe = { it.message ?: "failed" }, connectionLost = "lost", approvalGate = gate,
    )

    @Test fun openingAChatWithPendingApprovalsShowsOneGroupCard() = runTest {
        val c = controller(Gate(true))
        c.open(FixtureChatBackend.FIXTURE_APPROVAL_CHAT)
        advanceUntilIdle()
        val rows = c.approvals.value.rows(1_000)
        assertEquals(1, rows.size)
        val g = (rows.single() as ApprovalRow.Group).group
        assertEquals(5, g.cards.size)
        // the higher-risk one (price) starts unselected
        assertTrue(c.approvals.value.groups[g.id]!!.selection.on.size == 4)
    }

    @Test fun oneUnlockPerBatchAndDenyIsNeverGated() = runTest {
        val gate = Gate(true)
        val c = controller(gate)
        c.open(FixtureChatBackend.FIXTURE_APPROVAL_CHAT)
        advanceUntilIdle()
        val g = (c.approvals.value.rows(1_000).single() as ApprovalRow.Group).group
        c.decideGroup(g, approve = true, unlockTitle = "x", ids = g.cards.map { it.id }.toSet() - g.cards[3].id)
        advanceUntilIdle()
        assertEquals(1, gate.calls) // ONE unlock for the whole call
        assertEquals(1, c.approvals.value.cards.size) // the higher-risk item was not ticked: still waiting
        c.decideGroup(g, approve = false, unlockTitle = "x", only = g.cards[3].id)
        advanceUntilIdle()
        assertEquals(1, gate.calls) // deny: no unlock
        assertTrue(c.approvals.value.cards.isEmpty())
    }

    @Test fun anApproveWithoutALockOrRefusedDecidesNothing() = runTest {
        for (answer in listOf<Boolean?>(null, false)) {
            val c = controller(Gate(answer))
            c.open(FixtureChatBackend.FIXTURE_APPROVAL_CHAT)
            advanceUntilIdle()
            val g = (c.approvals.value.rows(1_000).single() as ApprovalRow.Group).group
            c.decideGroup(g, approve = true, unlockTitle = "x", ids = g.cards.map { it.id }.toSet())
            advanceUntilIdle()
            assertEquals(5, c.approvals.value.cards.size)
            assertEquals(if (answer == null) ApprovalNotice.NO_LOCK else ApprovalNotice.UNLOCK_FAILED, c.approvalNotice.value)
        }
    }

    @Test fun anEventForAnotherChatIsIgnoredAndABackendWithoutApprovalsShowsNone() = runTest {
        val c = controller(Gate(true))
        c.open(FixtureChatBackend.FIXTURE_APPROVAL_CHAT)
        advanceUntilIdle()
        val card = FixtureChatBackend.FIXTURE_APPROVAL_CARDS.first().copy(id = "e".repeat(32), conversationId = "other")
        c.conv.onServer(io.github.enricof64.eri.chat.FakeSocket(), ServerMessage.ApprovalRequested(conversationId = "other", approval = card))
        assertEquals(5, c.approvals.value.cards.size)
    }

    @Test fun theAnimationsPreferenceIsReadFromTheServer() = runTest {
        val c = controller(null, Backend(ChatPrefs(animations = "calm")))
        advanceUntilIdle()
        assertEquals("calm", c.animations.value)
        val none = controller(null)
        advanceUntilIdle()
        assertNull(none.animations.value) // null = playful
    }

    // SPEC 612: the shared cards ask for the unlock through the controller, so a missing lock still says so in the notice line
    @Test fun unlockThenRunsOnlyAfterAYesAndSaysWhyOtherwise() = runTest {
        for ((answer, notice) in listOf<Pair<Boolean?, ApprovalNotice?>>(true to null, null to ApprovalNotice.NO_LOCK, false to ApprovalNotice.UNLOCK_FAILED)) {
            val gate = Gate(answer)
            val c = controller(gate)
            var ran = 0
            c.unlockThen("x") { ran++ }
            advanceUntilIdle()
            assertEquals(1, gate.calls)
            assertEquals(if (answer == true) 1 else 0, ran)
            assertEquals(notice, c.approvalNotice.value)
        }
    }

    @Test fun decideGroupNowNeverAsksForTheUnlockItself() = runTest {
        val gate = Gate(true)
        val c = controller(gate)
        c.open(FixtureChatBackend.FIXTURE_APPROVAL_CHAT)
        advanceUntilIdle()
        val g = (c.approvals.value.rows(1_000).single() as ApprovalRow.Group).group
        c.decideGroupNow(g, approve = true, ids = g.cards.map { it.id }.toSet() - g.cards[3].id)
        advanceUntilIdle()
        assertEquals(0, gate.calls) // the card unlocked before calling
        assertEquals(1, c.approvals.value.cards.size)
    }
}
