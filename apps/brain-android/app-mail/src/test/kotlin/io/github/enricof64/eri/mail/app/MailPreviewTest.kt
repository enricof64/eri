// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mail.app

import io.github.enricof64.eri.mail.AccountChip
import io.github.enricof64.eri.mail.ConversationItem
import io.github.enricof64.eri.mail.MailAddress
import io.github.enricof64.eri.mail.app.push.MailPreviewLogic
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNotEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** The device-side preview of a new-mail wake-up, JVM only. All data invented. */
class MailPreviewTest {
    private fun item(cid: String, date: String, unread: Int = 1, labels: List<String> = listOf("INBOX"), snooze: String? = null, box: String = "home") =
        ConversationItem(cid = cid, mailbox = AccountChip(id = box, label = "Home"), subject = "Subject $cid", snippet = "First line of $cid",
            from = MailAddress("Nova", "nova@example.org"), date = date, unread = unread, labels = labels, snoozedUntil = snooze)

    @Test fun theMailboxComesFromTheWakeUpLinkOnly() {
        assertEquals("home", MailPreviewLogic.mailboxOf("brain://mail?mailbox=home"))
        assertNull(MailPreviewLogic.mailboxOf("brain://mail"))
        assertNull(MailPreviewLogic.mailboxOf("brain://today"))
        assertNull(MailPreviewLogic.mailboxOf(null))
    }

    @Test fun onlyUnreadInboxConversationsAreShownNewestFirstUpToTheCountAndTheCap() {
        val all = listOf(
            item("a", "2026-12-28T08:00:00Z"), item("b", "2026-12-28T09:00:00Z"), item("c", "2026-12-28T07:00:00Z", unread = 0),
            item("d", "2026-12-28T10:00:00Z", labels = listOf("ARCHIVE")), item("e", "2026-12-28T11:00:00Z", snooze = "2026-12-29T08:00:00Z"),
        )
        assertEquals(listOf("b", "a"), MailPreviewLogic.pick(all, 5).map { it.cid })
        assertEquals(listOf("b"), MailPreviewLogic.pick(all, 1).map { it.cid })
        val many = (1..9).map { item("m$it", "2026-12-28T0$it:00:00Z") }
        assertEquals(MailPreviewLogic.MAX, MailPreviewLogic.pick(many, null).size)
        assertEquals(MailPreviewLogic.MAX, MailPreviewLogic.pick(many, 50).size)
        assertEquals(1, MailPreviewLogic.pick(many, 0).size)                               // never an empty notification for a real wake-up
    }

    @Test fun theSummaryCountsTheMailsThatAreNotListed() {
        assertEquals(7, MailPreviewLogic.more(12, 5))
        assertEquals(0, MailPreviewLogic.more(3, 3))
        assertEquals(0, MailPreviewLogic.more(null, 3))
        assertEquals(0, MailPreviewLogic.more(2, 5))
    }

    @Test fun textIsOneClippedLine() {
        val long = item("x", "2026-12-28T08:00:00Z").copy(subject = "A\nvery   " + "long ".repeat(60), snippet = "line one\n\nline two " + "z".repeat(400))
        assertTrue(MailPreviewLogic.subject(long, "none").length <= 120 && '\n' !in MailPreviewLogic.subject(long, "none"))
        assertTrue(MailPreviewLogic.snippet(long).length <= 200 && '\n' !in MailPreviewLogic.snippet(long))
        assertEquals("none", MailPreviewLogic.subject(long.copy(subject = "  "), "none"))
        assertEquals("Nova", MailPreviewLogic.sender(long))
    }

    @Test fun idsAreStablePerConversationAndSeparatePerMailbox() {
        assertEquals(MailPreviewLogic.notificationId("home", "c1"), MailPreviewLogic.notificationId("home", "c1"))
        assertNotEquals(MailPreviewLogic.notificationId("home", "c1"), MailPreviewLogic.notificationId("work", "c1"))
        assertNotEquals(MailPreviewLogic.notificationId("home", "c1"), MailPreviewLogic.summaryId("home"))
        assertTrue(MailPreviewLogic.notificationId("home", "c1") > 0 && MailPreviewLogic.summaryId("home") > 0)
        assertEquals("mail:home", MailPreviewLogic.groupKey("home"))
        assertEquals("new_mail_a_b_c", MailPreviewLogic.channelId("a b/c"))
        assertTrue(MailPreviewLogic.channelId("x".repeat(200)).length <= 57)
    }
}
