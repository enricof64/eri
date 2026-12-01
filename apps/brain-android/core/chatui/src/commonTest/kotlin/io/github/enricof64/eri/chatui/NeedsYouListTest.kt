// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui

import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.needsyou.NeedsYou
import io.github.enricof64.eri.shared.needsyou.NeedsYouAction
import io.github.enricof64.eri.shared.needsyou.NeedsYouItem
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
import kotlin.test.assertNull

/** SPEC §421: the «Needs you» card above ERI Chat's list: loaded with the list, cleared when the server stops offering it, kept when a read fails. */
@OptIn(ExperimentalCoroutinesApi::class)
class NeedsYouListTest {
    private val job = SupervisorJob()
    @AfterTest fun stop() { job.cancel() }

    private class Backend(val inner: FixtureChatBackend = FixtureChatBackend(pieceDelayMs = 0, filters = true)) : ChatBackend by inner {
        var answer: Result<NeedsYou?> = Result.success(null)
        var askedLang: String? = null
        override suspend fun needsYou(lang: String?): NeedsYou? { askedLang = lang; return answer.getOrThrow() }
    }

    private fun TestScope.controller(b: ChatBackend) = ChatHost(
        backend = b, scope = CoroutineScope(StandardTestDispatcher(testScheduler) + job),
        hello = { ClientMessage.Hello(deviceId = "dev", appVersion = "1") },
        describe = { it.message ?: "failed" }, connectionLost = "lost",
    )

    private val card = NeedsYou(count = 2, items = listOf(
        NeedsYouItem(id = "ak:c1", kind = "ask", title = "Which month?", action = NeedsYouAction(target = "conversation", id = "c1")),
        NeedsYouItem(id = "ap:a1", kind = "approval", title = "Send it", action = NeedsYouAction(target = "approvals", id = "a1")),
    ))

    @Test fun theCardLoadsWithTheListAndGoesWhenTheServerStopsOfferingIt() = runTest {
        val b = Backend().apply { answer = Result.success(card) }
        val c = controller(b)
        assertNull(c.needsYou.value)
        c.refreshList(); advanceUntilIdle()
        assertEquals(card, c.needsYou.value)
        b.answer = Result.success(null)
        c.refreshList(); advanceUntilIdle()
        assertNull(c.needsYou.value)
    }

    @Test fun aFailedReadKeepsTheCardAndNeverBreaksTheList() = runTest {
        val b = Backend().apply { answer = Result.success(card) }
        val c = controller(b)
        c.refreshList(); advanceUntilIdle()
        b.answer = Result.failure(BrainApiException(0, "network", "offline"))
        c.refreshList(); advanceUntilIdle()
        assertEquals(card, c.needsYou.value)
        assertEquals(true, c.state.value.list.loaded)
    }

    @Test fun onlyAConversationRowOpensSomething() = runTest {
        val c = controller(Backend())
        c.refreshList(); advanceUntilIdle()
        c.openNeedsYou(card.items[1])                     // an approval: nothing navigates
        advanceUntilIdle()
        assertEquals(false, c.state.value.open)
    }

    @Test fun theCardIsAskedInThePhonesLanguage() = runTest {
        val b = Backend().apply { answer = Result.success(card) }
        val c = ChatHost(
            backend = b, scope = CoroutineScope(StandardTestDispatcher(testScheduler) + job),
            hello = { ClientMessage.Hello(deviceId = "dev", appVersion = "1", lang = "it") },
            describe = { it.message ?: "failed" }, connectionLost = "lost",
        )
        c.refreshList(); advanceUntilIdle()
        assertEquals("it", b.askedLang)
    }

    @Test fun theProposalsRowAsksThePanelToOpenTheInboxAndOnlyOnce() = runTest {
        val c = controller(Backend())
        val item = NeedsYouItem(id = "pr:p1", kind = "agent_proposal", title = "Create 2 drafts", action = NeedsYouAction(target = "agent_proposals", id = "p1"))
        assertNull(c.panelRequest.value)
        c.openNeedsYou(item)
        assertEquals(ChatHost.PANEL_PROPOSALS, c.panelRequest.value)
        c.consumePanelRequest()
        assertNull(c.panelRequest.value)
        assertEquals(false, c.state.value.open)           // it is a page of the panel, not a conversation
    }
}
