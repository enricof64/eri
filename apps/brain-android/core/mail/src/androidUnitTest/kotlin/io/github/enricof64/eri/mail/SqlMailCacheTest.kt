// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mail

import io.github.enricof64.eri.store.SqlDb
import io.github.enricof64.eri.store.openAndroidSqlDb
import kotlinx.coroutines.test.runTest
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config
import javax.crypto.spec.SecretKeySpec
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** The encrypted SQLite cache on the real framework SQLite (Robolectric): nothing readable at rest, a lost key is a miss, and the repository works over it. */
@Config(sdk = [34])
@RunWith(RobolectricTestRunner::class)
class SqlMailCacheTest {
    private val key = SecretKeySpec(ByteArray(32) { (it * 7).toByte() }, "AES")
    private val cipher = AesGcmPayloadCipher({ key })
    private var db: SqlDb? = null

    private fun open(name: String, c: PayloadCipher = cipher): SqlMailCache {
        val d = openAndroidSqlDb(RuntimeEnvironment.getApplication(), name, MailSchema); db = d
        return SqlMailCache(d, c)
    }

    private fun conv(cid: String, subject: String, ageMin: Int = 0, unread: Int = 1, starred: Boolean = false, labels: List<String> = listOf("INBOX")) =
        ConversationItem(cid, AccountChip("home", "Home", "alice@example.org"), subject = subject, snippet = "snippet of $subject", from = MailAddress("Bob", "bob@example.org"),
            date = MailDates.iso(1_798_000_000_000L - ageMin * 60_000L), unread = unread, starred = starred, labels = labels)

    @Test fun roundTripAndNothingReadableAtRest() {
        val c = open("t1.db")
        c.putConversations(listOf(conv("c1", "Top secret merger plans")))
        c.putMessages("home", "c1", listOf(ThreadMessage("m1", from = MailAddress("Bob", "bob@example.org"), subject = "Top secret merger plans", text = "The password is hunter2")))
        c.enqueue(OutboxEntry("e1", "home", "c1", "m1", MailOp.ARCHIVE, 5))
        c.snooze(DeviceSnooze("home", "c1", 99))
        assertEquals("Top secret merger plans", c.conversation("home", "c1")?.subject)
        assertEquals("The password is hunter2", c.messages("home", "c1").single().text)
        val raw = db!!.query("SELECT json AS v FROM conv UNION ALL SELECT json FROM msg UNION ALL SELECT payload FROM outbox UNION ALL SELECT payload FROM snooze") { it.string("v") }
        assertEquals(4, raw.size)
        for (cell in raw) for (needle in listOf("secret", "hunter2", "example.org", "merger")) assertFalse(cell.contains(needle, ignoreCase = true), "$needle in clear")
        val plainCols = db!!.query("SELECT mailbox, date_ms, in_inbox, unread, starred FROM conv") { listOf(it.string("mailbox"), it.long("date_ms"), it.long("in_inbox")) }.single()
        assertEquals("home", plainCols[0]); assertEquals(1L, plainCols[2])
        c.close()
    }

    @Test fun aLostKeyIsAMissAndATransplantedRowDoesNotOpen() {
        open("t2.db").also { it.putConversations(listOf(conv("c1", "A"), conv("c2", "B", ageMin = 5))); it.close() }
        val other = AesGcmPayloadCipher({ SecretKeySpec(ByteArray(32) { 9 }, "AES") })
        val lost = open("t2.db", other)
        assertNull(lost.conversation("home", "c1")); assertTrue(lost.inbox(InboxFilter(), 0, null, 10).isEmpty()); lost.close()
        val c = open("t2.db")
        db!!.execute("UPDATE conv SET json = (SELECT json FROM conv WHERE key = 'home|c2') WHERE key = 'home|c1'")
        assertNull(c.conversation("home", "c1"), "a ciphertext copied onto another row does not decrypt")
        assertEquals("B", c.conversation("home", "c2")?.subject)
        c.close()
    }

    @Test fun inboxFiltersOrderAndPaging() {
        val c = open("t3.db")
        c.putConversations(listOf(conv("a", "A", 1), conv("b", "B", 2, unread = 0), conv("c", "C", 3, starred = true), conv("d", "D", 4, labels = listOf("Archive")), conv("e", "E", 5)))
        val now = 1_798_000_000_000L
        assertEquals(listOf("a", "b", "c", "e"), c.inbox(InboxFilter(), now, null, 10).map { it.cid })
        assertEquals(listOf("a", "e"), c.inbox(InboxFilter(unreadOnly = true), now, null, 10).map { it.cid }.filter { it != "c" })
        assertEquals(listOf("c"), c.inbox(InboxFilter(starredOnly = true), now, null, 10).map { it.cid })
        assertEquals(listOf("a", "b"), c.inbox(InboxFilter(), now, null, 2).map { it.cid })
        assertEquals(listOf("c", "e"), c.inbox(InboxFilter(), now, MailDates.epochMs(conv("x", "", 2).date), 10).map { it.cid })
        c.snooze(DeviceSnooze("home", "a", now + 1000))
        assertEquals(listOf("b", "c", "e"), c.inbox(InboxFilter(), now, null, 10).map { it.cid })
        assertEquals(listOf("a", "b", "c", "e"), c.inbox(InboxFilter(), now + 2000, null, 10).map { it.cid })
        c.close()
    }

    @Test fun outboxKeepsItsOrderAndSurvivesReopening() {
        open("t4.db").also { c ->
            c.enqueue(OutboxEntry("e2", "home", "c9", "m9", MailOp.STAR, 2)); c.enqueue(OutboxEntry("e1", "work", "c1", "m1", MailOp.ARCHIVE, 1))
            c.updateOutbox(c.outbox().first().copy(attempts = 3, nextTryMs = 77, failedCode = "mail.write_off")); c.close()
        }
        val c = open("t4.db")
        val box = c.outbox()
        assertEquals(listOf("e2", "e1"), box.map { it.id }, "queue order, not alphabetical")
        assertEquals(3, box[0].attempts); assertEquals("mail.write_off", box[0].failedCode); assertEquals("m1", box[1].lastId)
        c.removeOutbox("e2"); assertEquals(listOf("e1"), c.outbox().map { it.id })
        c.close()
    }

    @Test fun evictionTrimsConversationsAndTheirMessagesAndKeepsTheOutbox() {
        val c = open("t5.db")
        val now = 1_798_000_000_000L
        val items = (0 until 520).map { conv("n$it", "N$it", ageMin = it * 60 * 24 * 2) }   // one every 2 days: 520 -> about 1040 days
        c.putConversations(items); c.putMessages("home", "n519", listOf(ThreadMessage("x", text = "old body"))); c.enqueue(OutboxEntry("e1", "home", "n519", "x", MailOp.STAR, 1))
        assertEquals(20, c.evict(CacheSize.RECENT, now))
        assertEquals(500, c.stats().conversations); assertEquals(0, c.stats().messages); assertEquals(1, c.outbox().size)
        assertEquals(0, c.evict(CacheSize.RECENT, now), "idempotent")
        c.close()
    }

    @Test fun settingsAndClear() {
        val c = open("t6.db")
        c.putSetting("cache_size", "MONTHS_3"); assertEquals("MONTHS_3", c.setting("cache_size")); c.putSetting("cache_size", null); assertNull(c.setting("cache_size"))
        c.putConversations(listOf(conv("a", "A"))); c.snooze(DeviceSnooze("home", "a", 5)); c.clear()
        assertEquals(0, c.stats().conversations); assertTrue(c.snoozes().isEmpty()); assertTrue(c.outbox().isEmpty())
        c.close()
    }

    @Test fun theRepositoryRunsOverTheSqlCacheLikeOverMemory() = runTest {
        var now = 1_798_000_000_000L
        val backend = FakeMailBackend({ now })
        val c = open("t7.db")
        val repo = MailRepository(backend, c, { now })
        repo.mailboxes()
        val item = repo.refreshInbox(InboxFilter(), 100).items.first { it.cid == "c01" }
        backend.offline = true
        assertEquals(ActResult.QUEUED, repo.act(item, MailOp.ARCHIVE))
        assertTrue(repo.localInbox(InboxFilter()).items.none { it.cid == "c01" })
        repo.snooze(repo.localInbox(InboxFilter()).items.first(), now + 1000)
        backend.offline = false; now += 600_000
        assertEquals(1, repo.flushOutbox().sent)
        assertEquals(1, repo.wakeDue())
        repo.conversation("home", "c03")
        backend.offline = true
        assertNotNull(repo.search("parcel").items.firstOrNull { it.cid == "c03" }, "offline search over the decrypted cache")
        assertEquals(0, repo.setCacheSize(CacheSize.RECENT)); assertEquals(CacheSize.RECENT, repo.cacheSize())
        c.close()
    }
}
