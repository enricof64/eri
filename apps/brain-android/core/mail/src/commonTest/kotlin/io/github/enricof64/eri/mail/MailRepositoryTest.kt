// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mail

import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

class MailRepositoryTest {
    private var now = 1_798_000_000_000L
    private val backend = FakeMailBackend({ now })
    private val cache = MemoryMailCache()
    private var n = 0
    private val repo = MailRepository(backend, cache, { now }) { "e" + (++n) }

    private suspend fun loaded(): List<ConversationItem> { repo.mailboxes(); return repo.refreshInbox(InboxFilter()).items }
    @Test fun theUnifiedInboxMergesAllMailboxesNewestFirstAndPages() = runTest {
        repo.mailboxes()
        val first = repo.refreshInbox(InboxFilter(), limit = 10)
        assertEquals(10, first.items.size); assertNotNull(first.nextCursor); assertFalse(first.fromCache)
        assertEquals(first.items.sortedByDescending { MailDates.epochMs(it.date) }, first.items)
        assertEquals(setOf("home", "work", "old", "nova"), backend.convs.map { it.chip.id }.toSet())
        val more = repo.moreInbox(InboxFilter(), first.nextCursor!!, 10)
        assertTrue(more.items.none { m -> first.items.any { it.key == m.key } })
        assertEquals(20, cache.inbox(InboxFilter(), now, null, 100).size)
    }

    @Test fun offlineTheCacheAnswersWithTheError() = runTest {
        loaded(); backend.offline = true
        val r = repo.refreshInbox(InboxFilter())
        assertTrue(r.fromCache); assertEquals(MailErrorKind.NETWORK, r.error?.kind); assertTrue(r.items.isNotEmpty())
        assertEquals("c01", r.items.first().cid)
    }

    @Test fun whatLeftTheInboxOnAnotherDeviceLeavesTheCache() = runTest {
        val before = loaded(); assertTrue(before.any { it.cid == "c01" })
        backend.convs.first { it.cid == "c01" }.labels.remove("INBOX")
        val r = repo.refreshInbox(InboxFilter())
        assertTrue(r.items.none { it.cid == "c01" })
        backend.offline = true
        assertTrue(repo.localInbox(InboxFilter()).items.none { it.cid == "c01" }, "the offline list agrees")
    }

    @Test fun archiveIsAppliedAtOnceQueuedAndSentOnceTheNetworkIsBack() = runTest {
        val item = loaded().first { it.cid == "c01" }
        backend.offline = true
        assertEquals(ActResult.QUEUED, repo.act(item, MailOp.ARCHIVE))
        assertTrue(repo.localInbox(InboxFilter()).items.none { it.cid == "c01" }, "gone from the list while offline")
        assertEquals(1, repo.pendingCount())
        assertEquals(1, repo.flushOutbox().stillQueued, "offline: stays queued"); assertEquals(1, repo.pendingCount())
        backend.offline = false; now += 10 * 60_000L
        val rep = repo.flushOutbox()
        assertEquals(1, rep.sent); assertEquals(0, repo.pendingCount())
        val sent = backend.actionLog.single()
        assertEquals("home", sent.first); assertEquals(MailOp.ARCHIVE, sent.second.single().op)
        assertEquals(listOf("c01.m0", "c01.m1", "c01.m2"), sent.second.single().ids, "every message of the conversation, not only the last")
        assertTrue("INBOX" !in backend.convs.first { it.cid == "c01" }.labels)
    }

    @Test fun theOppositeOfAQueuedChangeCancelsBoth() = runTest {
        val item = loaded().first { it.cid == "c02" }
        assertEquals(ActResult.QUEUED, repo.act(item, MailOp.STAR))
        assertEquals(ActResult.CANCELLED_PENDING, repo.act(item, MailOp.UNSTAR))
        assertEquals(0, repo.pendingCount()); assertFalse(cache.conversation("work", "c02")!!.starred)
        repo.flushOutbox(); assertTrue(backend.actionLog.isEmpty())
        assertEquals(ActResult.QUEUED, repo.act(item, MailOp.STAR)); assertEquals(ActResult.NOTHING_TO_DO, repo.act(item, MailOp.STAR))
        assertEquals(1, repo.pendingCount())
    }

    @Test fun aRefreshDoesNotUndoAChangeThatIsStillWaiting() = runTest {
        val item = loaded().first { it.cid == "c03" }
        backend.offline = false
        repo.act(item, MailOp.ARCHIVE)
        val r = repo.refreshInbox(InboxFilter(), 100)   // the server still lists it: the pending change wins on the phone
        assertTrue(r.items.none { it.cid == "c03" })
        assertFalse(cache.conversation("home", "c03")!!.inInbox)
    }

    @Test fun aMailboxThatRefusesWritesRollsTheChangeBackAndSaysWhy() = runTest {
        repo.mailboxes()
        val item = repo.refreshInbox(InboxFilter(), 100).items.first { it.cid == "c04" }   // mailbox "old": the person's switch is off
        assertEquals(ActResult.NOT_ALLOWED, repo.act(item, MailOp.ARCHIVE), "the screens do not even offer it")
        // the server changed its mind after the phone queued the change (writes switched off meanwhile)
        val home = repo.refreshInbox(InboxFilter(), 100).items.first { it.cid == "c01" }
        assertEquals(ActResult.QUEUED, repo.act(home, MailOp.ARCHIVE))
        backend.mailboxList[0] = backend.mailboxList[0].copy(writeEnabled = false, write = WriteInfo(true, false))
        val rep = repo.flushOutbox()
        assertEquals("mail.write_off", rep.rolledBack.single().code)
        assertTrue(cache.conversation("home", "c01")!!.inInbox, "rolled back on the phone")
        assertEquals(1, repo.failures().size); assertEquals(0, repo.pendingCount())
        repo.dismissFailures(); assertTrue(repo.failures().isEmpty())
    }

    @Test fun networkAndRateErrorsRetryWithBackoffAuthStopsEverything() = runTest {
        val item = loaded().first { it.cid == "c01" }
        repo.act(item, MailOp.STAR)
        backend.failActionsWith = MailError(MailErrorKind.RATE, "mail.rate")
        var rep = repo.flushOutbox()
        assertEquals(1, rep.stillQueued); assertTrue(rep.rolledBack.isEmpty())
        assertEquals(MailRepository.backoffMs(1), repo.cache.outbox().single().nextTryMs - now)
        assertEquals(0, repo.flushOutbox().sent, "not due yet")
        now += 40_000L; backend.failActionsWith = MailError(MailErrorKind.AUTH, "auth.token")
        rep = repo.flushOutbox(); assertTrue(rep.authFailed); assertEquals(1, repo.pendingCount())
        backend.failActionsWith = null; rep = repo.flushOutbox(); assertEquals(1, rep.sent)
    }

    @Test fun manyChangesGoInBatchesWithinTheServersLimits() = runTest {
        val all = repo.run { mailboxes(); refreshInbox(InboxFilter(), 100).items }.filter { it.mailbox.id == "home" || it.mailbox.id == "work" }
        all.forEach { repo.act(it, MailOp.STAR) }
        assertTrue(all.size > 20)
        repo.flushOutbox()
        assertEquals(0, repo.pendingCount())
        assertTrue(backend.actionLog.all { (_, ops) -> ops.size <= 20 && ops.sumOf { it.ids.size } <= 200 })
        assertEquals(backend.idempotencyKeys.size, backend.idempotencyKeys.toSet().size, "one key per call")
        assertTrue(backend.idempotencyKeys.all { it.length <= 80 })
    }

    @Test fun snoozeHidesOnThisDeviceOnlyAndComesBack() = runTest {
        val item = loaded().first { it.cid == "c02" }
        repo.snooze(item, now + SnoozePreset.HOURS_3.ms)
        assertTrue(repo.localInbox(InboxFilter()).items.none { it.cid == "c02" })
        assertTrue(repo.refreshInbox(InboxFilter(), 100).items.none { it.cid == "c02" }, "a refresh does not bring it back")
        assertEquals(0, backend.actionLog.size, "nothing was sent: the server has no snooze to set")
        assertEquals(0, repo.wakeDue()); now += SnoozePreset.HOURS_3.ms + 1
        assertEquals(1, repo.wakeDue())
        assertTrue(repo.localInbox(InboxFilter()).items.any { it.cid == "c02" })
        assertTrue(repo.snoozed().isEmpty())
    }

    @Test fun conversationLoadsTheNewestBodiesAndOfflineKeepsThem() = runTest {
        val item = loaded().first { it.cid == "c01" }
        val r = repo.conversation("home", item.cid, bodies = 2)
        assertEquals(3, r.messages.size); assertNull(r.messages[0].text); assertNotNull(r.messages[2].text); assertNotNull(r.messages[1].text)
        backend.offline = true
        val off = repo.conversation("home", item.cid)
        assertTrue(off.fromCache); assertEquals(MailErrorKind.NETWORK, off.error?.kind); assertNotNull(off.messages.last().text)
        backend.offline = false
        assertNotNull(repo.body("home", item.cid, "c01.m0")?.text)
    }

    @Test fun searchUsesTheServerThenTheCacheOffline() = runTest {
        loaded(); repo.conversation("home", "c01")
        val online = repo.search("dinner")
        assertFalse(online.fromCache); assertEquals("c01", online.items.single().cid)
        backend.offline = true
        assertEquals("c01", repo.search("small table").items.single().cid, "a word of the opened body")
        val off = repo.search("is:unread from:carla report")
        assertTrue(off.fromCache); assertEquals(listOf("c02"), off.items.map { it.cid })
        assertTrue(repo.search("   ").items.isEmpty())
    }

    @Test fun theSizeSettingIsRememberedAndTrimsTheCache() = runTest {
        repo.mailboxes(); repo.refreshInbox(InboxFilter(), 100)
        val total = cache.stats().conversations
        assertEquals(CacheSize.RECENT, repo.cacheSize())
        // the invented mailbox spans ~90 days; RECENT keeps 500 newest anyway, so nothing goes at this size...
        assertEquals(0, repo.setCacheSize(CacheSize.RECENT)); assertEquals(total, cache.stats().conversations)
        assertEquals(CacheSize.RECENT, repo.cacheSize())
    }

    @Test fun evictionKeepsTheWindowPlusTheNewestAndNeverMoreThanTheCap() {
        val day = MailDates.DAY_MS; val t = 1_798_000_000_000L
        fun rows(n: Int, ageDays: (Int) -> Int) = (0 until n).map { "k$it" to (t - ageDays(it) * day) }
        // 600 conversations, one per day: 30 days + the 500 newest = the 500 newest (the window is inside them)
        val gone = evictionVictims(rows(600) { it }, CacheSize.RECENT, t)
        assertEquals(100, gone.size); assertTrue((0 until 500).none { "k$it" in gone })
        // 20 conversations all older than 30 days: the 500 newest rule keeps them all
        assertTrue(evictionVictims(rows(20) { 100 + it }, CacheSize.RECENT, t).isEmpty())
        // 700 conversations 10 minutes apart: all inside the window, so the window keeps them
        assertTrue(evictionVictims((0 until 700).map { "k$it" to t - it * 600_000L }, CacheSize.RECENT, t).isEmpty())
        // 700 old conversations: 500 stay (the newest), 200 go
        assertEquals(200, evictionVictims(rows(700) { 100 + it }, CacheSize.RECENT, t).size)
        // a bigger window keeps more: 600 conversations 2 days apart, 12 months = 365 days -> 183 inside + 500 newest = 500
        assertEquals(100, evictionVictims(rows(600) { it * 2 }, CacheSize.MONTHS_12, t).size)
        // the cap is absolute
        assertEquals(10, evictionVictims(rows(5_010) { 0 }, CacheSize.RECENT, t).size)
        assertTrue(evictionVictims(rows(5_000) { 400 }, CacheSize.EVERYTHING, t).isEmpty())
    }

    @Test fun evictionDropsTheMessagesOfTheConversationsItDrops() = runTest {
        val old = ConversationItem("old1", AccountChip("home"), date = MailDates.iso(now - 400 * MailDates.DAY_MS), labels = listOf("INBOX"))
        val items = listOf(old) + (0 until 500).map { ConversationItem("n$it", AccountChip("home"), date = MailDates.iso(now - it * 60_000L), labels = listOf("INBOX")) }
        cache.putConversations(items); cache.putMessages("home", "old1", listOf(ThreadMessage("m1", text = "x")))
        assertEquals(1, cache.evict(CacheSize.RECENT, now))
        assertTrue(cache.messages("home", "old1").isEmpty()); assertNull(cache.conversation("home", "old1"))
    }
}
