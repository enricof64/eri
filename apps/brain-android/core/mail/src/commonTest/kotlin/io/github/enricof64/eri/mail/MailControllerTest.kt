// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mail

import kotlinx.coroutines.launch
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.runCurrent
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

    @Test fun aMailboxOrAliasAddedOnTheServerAppearsWithoutAnAppUpdateAndARemovedOneGoes() = runTest {
        val c = MailController(repo, this) { now }
        c.start(); advanceUntilIdle()
        assertEquals(listOf("nova"), c.inbox.value.agents.map { it.id })
        backend.mailboxList.add(MailboxInfo("vesper", "Vesper", "vesper@example.org", "imap", "live", ownerKind = "agent"))
        c.refreshMailboxes(force = true); advanceUntilIdle()
        assertEquals(listOf("nova", "vesper"), c.inbox.value.agents.map { it.id })
        assertEquals("vesper@example.org", c.inbox.value.agents.last().address)
        assertEquals(now, c.inbox.value.mailboxesAt)
        c.select(MailSelection.Folder("vesper")); advanceUntilIdle()
        backend.mailboxList.removeAll { it.id == "vesper" }
        c.refreshMailboxes(force = true); advanceUntilIdle()
        assertEquals(listOf("nova"), c.inbox.value.agents.map { it.id })
        assertEquals(MailSelection.AllAccounts, c.inbox.value.selection, "a selection that pointed at a removed mailbox falls back")
    }

    @Test fun aLabelOrAddressChangedOnTheServerShowsOnTheNextLook() = runTest {
        val c = MailController(repo, this) { now }
        c.start(); advanceUntilIdle()
        val i = backend.mailboxList.indexOfFirst { it.id == "nova" }
        backend.mailboxList[i] = backend.mailboxList[i].copy(label = "Vesper", address = "vesper@example.org")
        c.refreshMailboxes(force = true); advanceUntilIdle()
        val box = c.inbox.value.agents.single()
        assertEquals("Vesper", box.label); assertEquals("vesper@example.org", box.address)
    }

    @Test fun theLightRefreshUsesAShortCacheAndAPullToRefreshSkipsIt() = runTest {
        val c = MailController(repo, this) { now }
        c.start(); advanceUntilIdle()
        val n = backend.mailboxCalls
        c.refreshMailboxes(); advanceUntilIdle()
        assertEquals(n, backend.mailboxCalls, "fresh: not asked again")
        now += MAILBOXES_TTL_MS + 1
        c.refreshMailboxes(); advanceUntilIdle()
        assertEquals(n + 1, backend.mailboxCalls)
        c.refresh(); advanceUntilIdle()
        assertTrue(backend.mailboxCalls >= n + 2, "pull to refresh reads the list again")
    }

    @Test fun aFailedReadKeepsTheLastListAndTheOldTimestamp() = runTest {
        val c = MailController(repo, this) { now }
        c.start(); advanceUntilIdle()
        val at = c.inbox.value.mailboxesAt
        backend.offline = true; now += MAILBOXES_TTL_MS + 1
        c.refreshMailboxes(force = true); advanceUntilIdle()
        assertEquals(4, c.inbox.value.accounts.size); assertEquals(at, c.inbox.value.mailboxesAt)
    }

    @Test fun theServersWordOnItsEventStreamKeepsTheListCurrentWithoutAnAppUpdate() = runTest {
        val c = MailController(repo, this) { now }
        c.start(); advanceUntilIdle()
        val follow = launch { c.followServer() }
        runCurrent()
        backend.mailboxList.add(MailboxInfo("vesper", "Vesper", "vesper@example.org", "imap", "live", ownerKind = "agent"))
        backend.serverEvents.emit(Unit); runCurrent()
        assertEquals(listOf("nova", "vesper"), c.inbox.value.agents.map { it.id })
        backend.mailboxList.removeAll { it.id == "vesper" }
        backend.serverEvents.emit(Unit); runCurrent()
        assertEquals(listOf("nova"), c.inbox.value.agents.map { it.id })
        follow.cancel()
    }

    @Test fun followingTheServerReadsTheListAtOnceAndStopsWhenTheAppLeavesTheFront() = runTest {
        val c = MailController(repo, this) { now }
        c.start(); advanceUntilIdle()
        backend.mailboxList.add(MailboxInfo("vesper", "Vesper", "vesper@example.org", "imap", "live", ownerKind = "agent"))
        now += MAILBOXES_TTL_MS + 1
        val follow = launch { c.followServer() }
        runCurrent()
        assertEquals(listOf("nova", "vesper"), c.inbox.value.agents.map { it.id }, "the list was read on return to the front")
        follow.cancel(); advanceUntilIdle()
        assertTrue(follow.isCancelled)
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

    private suspend fun kotlinx.coroutines.test.TestScope.started(): MailController { val c = MailController(repo, this) { now }; c.start(); advanceUntilIdle(); return c }
    private fun reads() = backend.actionLog.count { (_, ops) -> ops.any { it.op == MailOp.READ } }

    @Test fun readMarkWaitsAShortWhileAndThenOffersUndo() = runTest {
        val c = started()
        val item = c.inbox.value.items.first { it.cid == "c01" }
        c.open(item); runCurrent()
        assertEquals(0, reads(), "nothing is marked the instant the conversation opens")
        advanceUntilIdle()
        assertEquals(1, reads())
        assertNull(c.notice.value, "opening a message is silent: no snackbar")
        assertFalse(c.inbox.value.items.first { it.cid == "c01" }.isUnread)
    }

    @Test fun leavingBeforeThePauseEndsMarksNothing() = runTest {
        val c = started()
        c.open(c.inbox.value.items.first { it.cid == "c01" }); runCurrent()
        c.close(); advanceUntilIdle()
        assertEquals(0, reads())
    }

    @Test fun theSettingTurnsItOffAndItIsRemembered() = runTest {
        val c = started()
        c.setMarkReadOnOpen(false)
        assertFalse(c.inbox.value.markReadOnOpen)
        c.open(c.inbox.value.items.first { it.cid == "c01" }); advanceUntilIdle()
        assertEquals(0, reads())
        val again = MailController(repo, this) { now }; again.start(); advanceUntilIdle()
        assertFalse(again.inbox.value.markReadOnOpen)
    }

    @Test fun aMailboxThatDoesNotTakeWritesIsNeverTouchedAndNoNoticeAppears() = runTest {
        val c = started()
        val old = c.inbox.value.items.first { it.mailbox.id == "old" && it.isUnread }
        c.open(old); advanceUntilIdle()
        assertEquals(0, reads()); assertNull(c.notice.value)
    }

    @Test fun askingForASwitchSendsNothingUntilThePersonConfirms() = runTest {
        val c = started()
        val box = c.inbox.value.accounts.first { it.id == "old" }
        c.flags.request(box, MailboxFlag.WRITE); advanceUntilIdle()
        assertTrue(backend.flagCalls.isEmpty(), "request alone never reaches the server")
        assertEquals(MailboxFlag.WRITE, c.flags.pending.value?.flag)
        c.flags.cancel(); c.flags.confirm(); advanceUntilIdle()
        assertTrue(backend.flagCalls.isEmpty(), "a cancelled request cannot be confirmed")
        c.flags.request(box, MailboxFlag.SEND); c.flags.confirm(); advanceUntilIdle()
        assertEquals(listOf(Triple("old", MailboxFlag.SEND, true)), backend.flagCalls)
        assertTrue(c.inbox.value.accounts.first { it.id == "old" }.send.enabled, "the list reloads after the change")
        c.flags.turnOff("old", MailboxFlag.SEND); advanceUntilIdle()
        assertFalse(c.inbox.value.accounts.first { it.id == "old" }.send.enabled)
    }
}

/** An agent mailbox lists messages: a thread with several messages gives repeated thread ids, and a repeated list key crashes the lazy list. */
class AgentMailboxListTest {
    private var now = 1_798_000_000_000L
    private val fake = FakeMailBackend({ now })

    private class Rows(val inner: FakeMailBackend, val rows: List<ConversationItem>, val boom: Boolean = false) : MailBackend by inner {
        override suspend fun boxMessages(mailbox: String, container: String?, cursor: String?, limit: Int): InboxPage {
            if (boom) throw IllegalStateException("not a mail error")
            return InboxPage(rows, null)
        }
    }

    private fun row(id: String, thread: String, unread: Int) = ConversationItem(cid = thread, mailbox = AccountChip(id = "nova"), lastId = id, threadId = thread, unread = unread, date = "2026-12-0${id.last()}T10:00:00Z")

    @Test fun twoMessagesOfOneThreadInAnAgentMailboxAreOneRowWithUniqueKeys() = runTest {
        val rows = listOf(row("m3", "t1", 0), row("m2", "t1", 1), row("m1", "t2", 0))
        val c = MailController(MailRepository(Rows(fake, rows), MemoryMailCache(), { now }), this) { now }
        c.start(); advanceUntilIdle()
        c.select(MailSelection.Folder("nova")); advanceUntilIdle()
        val items = c.inbox.value.items
        assertEquals(items.map { it.key }.distinct(), items.map { it.key }, "no repeated key")
        assertEquals(2, items.size); assertEquals(2, items.first { it.cid == "t1" }.count); assertEquals(1, items.first { it.cid == "t1" }.unread)
    }

    @Test fun anUnexpectedFailureReadingAnAgentMailboxIsAnErrorStateNotACrash() = runTest {
        val c = MailController(MailRepository(Rows(fake, emptyList(), boom = true), MemoryMailCache(), { now }), this) { now }
        c.start(); advanceUntilIdle()
        c.select(MailSelection.Folder("nova")); advanceUntilIdle()
        assertNotNull(c.inbox.value.error); assertTrue(c.inbox.value.items.isEmpty()); assertFalse(c.inbox.value.loading)
    }
}
