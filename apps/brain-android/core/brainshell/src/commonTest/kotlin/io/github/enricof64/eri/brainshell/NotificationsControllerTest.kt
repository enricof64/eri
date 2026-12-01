// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell

import io.github.enricof64.eri.brainshell.sections.INBOX_UNREAD
import io.github.enricof64.eri.brainshell.sections.InboxBackend
import io.github.enricof64.eri.brainshell.sections.InboxNotice
import io.github.enricof64.eri.brainshell.sections.InboxState
import io.github.enricof64.eri.brainshell.sections.Load
import io.github.enricof64.eri.brainshell.sections.NotificationsController
import io.github.enricof64.eri.shared.model.ApprovalRequest
import io.github.enricof64.eri.shared.model.InboxCache
import io.github.enricof64.eri.shared.model.InboxNotification
import io.github.enricof64.eri.shared.model.InboxPage
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.profile.KeyValueStorage
import io.github.enricof64.eri.today.ErrorKind
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.launch
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertIs
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** Notifiche (SPEC 603): what Android's view model did, tested without a network or a ViewModel. */
@OptIn(ExperimentalCoroutinesApi::class)
class NotificationsControllerTest {
    private fun n(id: String, read: Boolean = false, category: String = "job") = InboxNotification(id, category = category, title = id, read = read)

    private class Fake : InboxBackend {
        var rows = listOf<InboxNotification>()
        var next: Double? = null
        var unread = 0
        var fail: Exception? = null
        var approvalsFail = false
        var approvals = listOf<ApprovalRequest>()
        val pages = mutableListOf<Triple<Boolean, String?, Double?>>()
        val read = mutableListOf<String>()
        val deleted = mutableListOf<String>()
        var deleteFail: Exception? = null
        val resumed = mutableListOf<String>()
        var resumeLink: String? = "brain://chat/c1"
        var resumeFail: Exception? = null
        var allRead = 0
        var more = listOf<InboxNotification>()
        override suspend fun page(unreadOnly: Boolean, category: String?, before: Double?): InboxPage {
            pages += Triple(unreadOnly, category, before)
            fail?.let { throw it }
            return if (before != null) InboxPage(more, null, unread) else InboxPage(rows, next, unread)
        }
        override suspend fun unread() = unread
        override suspend fun approvals(): List<ApprovalRequest> { if (approvalsFail) throw IllegalStateException("403"); return approvals }
        override suspend fun markRead(id: String): Int? { read += id; return unread - 1 }
        var markAllFail = false
        override suspend fun markAllRead() { if (markAllFail) throw IllegalStateException("offline"); allRead++ }
        override suspend fun delete(id: String): Int? { deleteFail?.let { throw it }; deleted += id; return null }
        override suspend fun resumeInChat(eventId: String): String? { resumeFail?.let { throw it }; resumed += eventId; return resumeLink }
    }

    private class Mem : KeyValueStorage {
        val m = HashMap<String, String>()
        override fun getString(key: String) = m[key]
        override fun putString(key: String, value: String?) { if (value == null) m.remove(key) else m[key] = value }
    }

    /** Not the test's own scope: the controller keeps listening for a push, and `runTest` would wait for that. */
    private fun TestScope.scope() = TestScope(StandardTestDispatcher(testScheduler))

    private fun rows(c: NotificationsController) = assertIs<Load.Loaded<List<InboxNotification>>>(c.state.value.list).value

    @Test fun startLoadsOnceAndTheCounterFollowsTheServer() = runTest {
        val f = Fake().apply { rows = listOf(n("a"), n("b")); unread = 2; next = 5.0 }
        val inbox = InboxState(); val c = NotificationsController(f, scope(), inbox)
        assertTrue(c.start()); assertFalse(c.start()); testScheduler.advanceUntilIdle()
        assertEquals(1, f.pages.size)
        assertEquals(2, rows(c).size); assertEquals(5.0, c.state.value.nextBefore); assertEquals(2, inbox.unread.value)
    }

    @Test fun aFilterAsksTheServerForItAndLoadOlderAppendsWithoutDuplicates() = runTest {
        val f = Fake().apply { rows = listOf(n("a")); next = 9.0; more = listOf(n("a"), n("z")) }
        val c = NotificationsController(f, scope(), InboxState())
        c.start(); testScheduler.advanceUntilIdle()
        c.setFilter(INBOX_UNREAD); testScheduler.advanceUntilIdle()
        c.setFilter("alert"); testScheduler.advanceUntilIdle()
        assertEquals(listOf(Triple(false, null, null), Triple(true, null, null), Triple(false, "alert", null)), f.pages.map { it })
        c.loadMore(); testScheduler.advanceUntilIdle()
        assertEquals(Triple(false, "alert", 9.0), f.pages.last())
        assertEquals(listOf("a", "z"), rows(c).map { it.id })
        assertNull(c.state.value.nextBefore); assertFalse(c.state.value.loadingMore)
    }

    @Test fun markingReadIsOptimisticOnceAndTheServerCounterWins() = runTest {
        val f = Fake().apply { rows = listOf(n("a"), n("b", read = true)); unread = 5 }
        val inbox = InboxState(); val c = NotificationsController(f, scope(), inbox)
        c.start(); testScheduler.advanceUntilIdle()
        c.markRead("a"); c.markRead("a"); c.markRead("b"); c.markRead("nope")
        assertEquals(4, inbox.unread.value)
        testScheduler.advanceUntilIdle()
        assertEquals(listOf("a"), f.read)
        assertTrue(rows(c).first { it.id == "a" }.read)
    }

    @Test fun deletingDropsTheRowAndAFailureBringsItBackWithASentence() = runTest {
        val f = Fake().apply { rows = listOf(n("a"), n("b", read = true)); unread = 1 }
        val inbox = InboxState(); val c = NotificationsController(f, scope(), inbox)
        c.start(); testScheduler.advanceUntilIdle()
        c.delete("a"); testScheduler.advanceUntilIdle()
        assertEquals(listOf("b"), rows(c).map { it.id }); assertEquals(0, inbox.unread.value); assertEquals(listOf("a"), f.deleted)
        f.deleteFail = BrainApiException(500, "boom", "server error")
        f.unread = 0
        c.delete("b"); testScheduler.advanceUntilIdle()
        assertEquals(listOf("b"), rows(c).map { it.id })
        assertEquals(InboxNotice.Failed(ErrorKind.SERVER), c.state.value.notice)
        c.noticeShown(); assertNull(c.state.value.notice)
    }

    @Test fun markAllSaysSoAndAFailureRestoresTheRows() = runTest {
        val f = Fake().apply { rows = listOf(n("a"), n("b")); unread = 2 }
        val inbox = InboxState(); val c = NotificationsController(f, scope(), inbox)
        c.start(); testScheduler.advanceUntilIdle()
        c.markAllRead(); assertEquals(0, inbox.unread.value); testScheduler.advanceUntilIdle()
        assertEquals(InboxNotice.AllMarked, c.state.value.notice); assertTrue(rows(c).all { it.read })
    }

    @Test fun anUnreachableServerKeepsTheRowsOffline() = runTest {
        val f = Fake().apply { rows = listOf(n("a")) }
        val c = NotificationsController(f, scope(), InboxState())
        f.fail = BrainApiException(401, "unauthorized", "no")
        c.start(); testScheduler.advanceUntilIdle()
        assertEquals(Load.Failed(ErrorKind.AUTH), c.state.value.list)
        f.fail = null; c.reload(); testScheduler.advanceUntilIdle()
        assertFalse(c.state.value.offline)
        f.fail = IllegalStateException("down"); c.reload(); testScheduler.advanceUntilIdle()
        assertTrue(c.state.value.offline); assertEquals(1, rows(c).size)
    }

    @Test fun theUnfilteredPageIsKeptOnThePhoneAndShownFirstNextTime() = runTest {
        val f = Fake().apply { rows = listOf(n("a"), n("b")); unread = 2 }
        val store = Mem(); val cache = InboxCache(store)
        NotificationsController(f, scope(), InboxState(), cache) { "p1" }.also { it.start(); testScheduler.advanceUntilIdle() }
        assertNotNull(cache.load("p1")); assertNull(cache.load("p2"))
        f.fail = IllegalStateException("down")
        val again = NotificationsController(f, scope(), InboxState(), cache) { "p1" }
        again.start(); testScheduler.advanceUntilIdle()
        assertEquals(2, rows(again).size); assertTrue(again.state.value.offline)   // the copy stays on screen when the server does not answer
    }

    @Test fun approvalsAreListedAndAFailureIsAnEmptyList() = runTest {
        val f = Fake().apply { rows = listOf(n("a")); approvals = listOf(ApprovalRequest("r1", text = "restart x")) }
        val c = NotificationsController(f, scope(), InboxState())
        c.start(); testScheduler.advanceUntilIdle()
        assertEquals(listOf("r1"), c.state.value.approvals.map { it.id })
        f.approvalsFail = true; c.refreshApprovals(); testScheduler.advanceUntilIdle()
        assertTrue(c.state.value.approvals.isEmpty())
    }

    @Test fun aPushWhileOpenReloadsAndFocusReadsAndExpands() = runTest {
        val f = Fake().apply { rows = listOf(n("a")); unread = 1 }
        val inbox = InboxState(); val c = NotificationsController(f, scope(), inbox)
        c.start(); testScheduler.advanceUntilIdle()
        f.rows = listOf(n("new"), n("a")); inbox.changed(); testScheduler.advanceUntilIdle()
        assertEquals(listOf("new", "a"), rows(c).map { it.id })
        c.focus("new"); testScheduler.advanceUntilIdle()
        assertEquals("new", c.state.value.focus); assertTrue("new" in c.state.value.expanded); assertEquals(listOf("new"), f.read)
        c.clearFocus(); assertNull(c.state.value.focus)
    }

    @Test fun resetIsAnotherPersonAndPreviewFreezesTheList() = runTest {
        val f = Fake().apply { rows = listOf(n("a")) }
        val c = NotificationsController(f, scope(), InboxState())
        c.start(); c.setFilter("alert"); testScheduler.advanceUntilIdle()
        c.reset(); testScheduler.advanceUntilIdle()
        assertNull(c.state.value.filter); assertNull(f.pages.last().second)
        c.preview(listOf(n("p")), offline = true, nextBefore = 1.0, expanded = setOf("p"))
        assertEquals(listOf("p"), rows(c).map { it.id }); assertTrue(c.state.value.offline); assertEquals(setOf("p"), c.state.value.expanded)
    }

    // SPEC 705: «Riprendi in chat» on an infra alert
    private fun alert(id: String) = InboxNotification(id, category = "job", title = id, resumeEvent = "ev-$id")

    @Test fun resumeAsksTheServerForTheEventAndHandsTheLinkOver() = runTest {
        val f = Fake().apply { rows = listOf(alert("a"), n("b")) ; unread = 2 }
        val c = NotificationsController(f, scope(), InboxState())
        c.start(); testScheduler.advanceUntilIdle()
        val opened = mutableListOf<String>()
        c.resume(rows(c).first { it.id == "b" }) { opened += it; true }          // no resume_event: nothing happens
        testScheduler.advanceUntilIdle()
        assertTrue(f.resumed.isEmpty() && opened.isEmpty())
        c.resume(rows(c).first { it.id == "a" }) { opened += it; true }
        assertEquals("a", c.state.value.resuming)
        testScheduler.advanceUntilIdle()
        assertEquals(listOf("ev-a"), f.resumed); assertEquals(listOf("brain://chat/c1"), opened)
        assertNull(c.state.value.resuming); assertNull(c.state.value.notice)
        assertTrue(rows(c).first { it.id == "a" }.read)                          // the alert is read once it is carried on
    }

    @Test fun resumeSaysSoWhenNothingCanOpenTheChatOrTheServerFails() = runTest {
        val f = Fake().apply { rows = listOf(alert("a")) }
        val c = NotificationsController(f, scope(), InboxState())
        c.start(); testScheduler.advanceUntilIdle()
        c.resume(rows(c).single()) { false }; testScheduler.advanceUntilIdle()
        assertEquals(InboxNotice.NoChatApp, c.state.value.notice); assertNull(c.state.value.resuming)
        c.noticeShown()
        f.resumeFail = BrainApiException(404, "proactive.not_found", "event not found")      // the flag was turned off meanwhile
        c.resume(rows(c).single()) { true }; testScheduler.advanceUntilIdle()
        assertIs<InboxNotice.Failed>(c.state.value.notice); assertNull(c.state.value.resuming)
    }

    @Test fun aSecondTapWhileOneIsInFlightIsIgnored() = runTest {
        val f = Fake().apply { rows = listOf(alert("a")) }
        val c = NotificationsController(f, scope(), InboxState())
        c.start(); testScheduler.advanceUntilIdle()
        val a = rows(c).single()
        c.resume(a) { true }; c.resume(a) { true }; testScheduler.advanceUntilIdle()
        assertEquals(1, f.resumed.size)
    }

    // the launcher badge counts the system notifications still in the drawer: every way of resolving a row tells Android
    @Test fun readingDeletingAndMarkingAllEmitResolvedEventsOnlyAfterTheServerTookThem() = runTest {
        val f = Fake().apply { rows = listOf(n("a"), n("b"), n("c")); unread = 3 }
        val inbox = InboxState(); val c = NotificationsController(f, scope(), inbox)
        val events = mutableListOf<InboxState.Resolved>()
        backgroundScope.launch(kotlinx.coroutines.test.UnconfinedTestDispatcher(testScheduler)) { inbox.resolved.collect { events += it } }
        c.start(); testScheduler.advanceUntilIdle()
        c.markRead("a"); testScheduler.advanceUntilIdle()
        assertEquals(listOf(setOf("a")), events.map { it.ids })
        c.delete("b"); testScheduler.advanceUntilIdle()
        assertEquals(setOf("b"), events.last().ids)
        c.markAllRead(); testScheduler.advanceUntilIdle()
        assertNull(events.last().ids, "null = every archive notification")
        assertEquals(3, events.size)
    }

    @Test fun aFailedMarkAllReadClearsNothing() = runTest {
        val f = Fake().apply { rows = listOf(n("a")); unread = 1 }
        val inbox = InboxState(); val c = NotificationsController(f, scope(), inbox)
        val events = mutableListOf<InboxState.Resolved>()
        backgroundScope.launch(kotlinx.coroutines.test.UnconfinedTestDispatcher(testScheduler)) { inbox.resolved.collect { events += it } }
        c.start(); testScheduler.advanceUntilIdle()
        f.markAllFail = true
        c.markAllRead(); testScheduler.advanceUntilIdle()
        assertTrue(events.isEmpty())
    }
}
