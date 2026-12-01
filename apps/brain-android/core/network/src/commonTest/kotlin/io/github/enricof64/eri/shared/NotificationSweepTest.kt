// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.push.NotificationSweep
import io.github.enricof64.eri.shared.push.PostedNotification
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

/** What leaves the drawer when something is read in the app (the launcher badge counts the drawer). */
class NotificationSweepTest {
    private fun archived(id: Int, row: String, at: Long = 100) = PostedNotification(id, null, at, archiveId = row)
    private fun about(id: Int, key: String, at: Long = 100) = PostedNotification(id, null, at, key = key)
    private val drawer = listOf(archived(1, "a"), archived(2, "b"), archived(3, "c"), about(4, "conv1"), about(5, "code:s1"))

    @Test fun readingOneRowClearsOnlyItsNotification() {
        assertEquals(listOf(2), NotificationSweep.archiveRead(drawer, setOf("b"), cutoff = 200).map { it.id })
    }

    @Test fun markAllReadClearsEveryArchiveNotificationButNotAConversationOne() {
        assertEquals(listOf(1, 2, 3), NotificationSweep.archiveRead(drawer, null, cutoff = 200).map { it.id })
    }

    @Test fun aPushThatArrivedWhileTheRequestWasInFlightStays() {
        val withNew = drawer + archived(9, "new", at = 300)
        assertEquals(listOf(1, 2, 3), NotificationSweep.archiveRead(withNew, null, cutoff = 200).map { it.id })
    }

    @Test fun theServersUnreadListJudgesTheDrawer() {
        assertEquals(listOf(1, 3), NotificationSweep.archiveAgainstUnread(drawer, setOf("b"), complete = true, cutoff = 200).map { it.id })
        assertEquals(listOf(1, 2, 3), NotificationSweep.archiveAgainstUnread(drawer, emptySet(), complete = false, cutoff = 200).map { it.id }, "nothing unread: all go")
        assertTrue(NotificationSweep.archiveAgainstUnread(drawer, setOf("b"), complete = false, cutoff = 200).isEmpty(), "a partial list cannot say")
    }

    @Test fun anUnstampedNotificationIsNeverChosen() {
        val foreground = PostedNotification(7, "svc", 100)
        assertTrue(NotificationSweep.archiveRead(listOf(foreground), null, 200).isEmpty())
        assertTrue(NotificationSweep.conversationsRead(listOf(foreground), setOf("x"), emptySet()).isEmpty())
    }

    @Test fun conversationsThatAreListedAndNotUnreadAreStale() {
        val got = NotificationSweep.conversationsRead(drawer, known = setOf("conv1", "other"), unread = emptySet())
        assertEquals(listOf(4), got.map { it.id })
        assertTrue(NotificationSweep.conversationsRead(drawer, known = setOf("conv1"), unread = setOf("conv1")).isEmpty())
        assertTrue(NotificationSweep.conversationsRead(drawer, known = emptySet(), unread = emptySet()).isEmpty(), "not in the page: no verdict")
        assertEquals(listOf(5), NotificationSweep.conversationOpened(drawer, "code:s1").map { it.id })
    }
}
