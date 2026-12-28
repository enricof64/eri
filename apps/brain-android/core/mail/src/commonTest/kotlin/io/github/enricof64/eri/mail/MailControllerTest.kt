// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mail

import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertIs
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

class MailControllerTest {
    private var now = 1_798_000_000_000L
    private val backend = FakeMailBackend({ now })
    private val repo = MailRepository(backend, MemoryMailCache(), { now })

    @Test fun startShowsTheInboxAndKnowsWhichMailboxesTakeWrites() = runTest {
        val c = MailController(repo, this) { now }
        c.start(); advanceUntilIdle()
        val s = c.inbox.value
        assertFalse(s.loading); assertFalse(s.offline); assertTrue(s.items.isNotEmpty())
        assertTrue(s.canWrite("home")); assertFalse(s.canWrite("old")); assertFalse(s.canWrite("nope"))
        assertEquals(4, s.accounts.size); assertEquals(3, s.persons.size); assertEquals(listOf("nova"), s.agents.map { it.id })
    }

    @Test fun aNotificationLinkOpensTheConversationByItsIdsWithoutQueueingAChange() = runTest {
        val c = MailController(repo, this) { now }
        c.start(); advanceUntilIdle()
        val item = c.inbox.value.items.first { it.cid == "c01" }
        c.openById(item.mailbox.id, "c01"); advanceUntilIdle()
        val t = c.thread.value
        assertNotNull(t); assertEquals("c01", t.item.cid); assertTrue(t.messages.isNotEmpty())
        assertEquals(0, repo.pendingCount())
    }

    @Test fun offlineItShowsTheCopyWithABannerStateAndComesBack() = runTest {
        val c = MailController(repo, this) { now }
        c.start(); advanceUntilIdle()
        backend.offline = true; c.refresh(); advanceUntilIdle()
        assertTrue(c.inbox.value.offline); assertEquals(MailErrorKind.NETWORK, c.inbox.value.error?.kind); assertTrue(c.inbox.value.items.isNotEmpty())
        backend.offline = false; c.refresh(); advanceUntilIdle()
        assertFalse(c.inbox.value.offline); assertNull(c.inbox.value.error)
    }

    @Test fun archiveLeavesTheListAtOnceWithAnUndoThatBringsItBack() = runTest {
        val c = MailController(repo, this) { now }
        c.start(); advanceUntilIdle()
        val item = c.inbox.value.items.first { it.cid == "c01" }
        backend.offline = true
        c.act(item, MailOp.ARCHIVE); advanceUntilIdle()
        assertTrue(c.inbox.value.items.none { it.cid == "c01" }); assertEquals(1, c.inbox.value.pending)
        val n = assertIs<MailNotice.Done>(c.notice.value)
        c.undo(n); advanceUntilIdle()
        assertTrue(c.inbox.value.items.any { it.cid == "c01" }); assertEquals(0, c.inbox.value.pending, "the queued change was cancelled, nothing to send")
    }

    @Test fun aMailboxWithoutWritesGivesANoticeNotAQueue() = runTest {
        val c = MailController(repo, this) { now }
        c.start(); advanceUntilIdle()
        c.act(c.inbox.value.items.first { it.mailbox.id == "old" }, MailOp.STAR); advanceUntilIdle()
        assertEquals(MailNotice.NoWrite, c.notice.value); assertEquals(0, c.inbox.value.pending)
    }

    @Test fun openingAnUnreadConversationLoadsItAndMarksItRead() = runTest {
        val c = MailController(repo, this) { now }
        c.start(); advanceUntilIdle()
        val item = c.inbox.value.items.first { it.cid == "c01" }; assertTrue(item.isUnread)
        c.open(item); advanceUntilIdle()
        val t = assertNotNull(c.thread.value)
        assertFalse(t.loading); assertEquals(3, t.messages.size); assertNotNull(t.messages.last().text)
        assertTrue(backend.actionLog.any { (_, ops) -> ops.any { it.op == MailOp.READ } }, "the read mark went through the outbox to the server")
        assertFalse(c.inbox.value.items.first { it.cid == "c01" }.isUnread)
        c.close(); assertNull(c.thread.value)
    }

    @Test fun snoozeAndSearchAndTheSizeSetting() = runTest {
        val c = MailController(repo, this) { now }
        c.start(); advanceUntilIdle()
        val item = c.inbox.value.items.first { it.cid == "c02" }
        c.snooze(item, SnoozePreset.TOMORROW); advanceUntilIdle()
        assertTrue(c.inbox.value.items.none { it.cid == "c02" }); assertEquals(1, c.inbox.value.snoozed)
        assertIs<MailNotice.Snoozed>(c.notice.value).also { c.undo(it) }; advanceUntilIdle()
        assertTrue(c.inbox.value.items.any { it.cid == "c02" }); assertEquals(0, c.inbox.value.snoozed)
        c.runSearch("report"); advanceUntilIdle()
        assertEquals(listOf("c02"), c.search.value.items.map { it.cid }); assertFalse(c.search.value.loading)
        c.clearSearch(); assertEquals("", c.search.value.query)
        c.setCacheSize(CacheSize.MONTHS_3); advanceUntilIdle()
        assertEquals(CacheSize.MONTHS_3, c.inbox.value.cacheSize)
    }

    @Test fun filterByUnreadAndAccount() = runTest {
        val c = MailController(repo, this) { now }
        c.start(); advanceUntilIdle()
        c.setFilter(InboxFilter(accounts = listOf("work"), unreadOnly = true)); advanceUntilIdle()
        assertTrue(c.inbox.value.items.isNotEmpty()); assertTrue(c.inbox.value.items.all { it.mailbox.id == "work" && it.isUnread })
    }

    @Test fun clearingTheCopyKeepsTheOutboxAndRefills() = runTest {
        val c = MailController(repo, this) { now }
        c.start(); advanceUntilIdle()
        backend.offline = true
        c.act(c.inbox.value.items.first { it.cid == "c01" }, MailOp.STAR); advanceUntilIdle()
        backend.offline = false
        c.clearCopy(); advanceUntilIdle()
        assertTrue(c.inbox.value.items.isNotEmpty()); assertEquals(0, c.inbox.value.pending, "the queued star was sent on the refill")
        assertTrue(backend.convs.first { it.cid == "c01" }.starred)
    }
}
