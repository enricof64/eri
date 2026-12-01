// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.push.ConversationFocus
import io.github.enricof64.eri.shared.push.NotificationGate
import io.github.enricof64.eri.shared.push.NotifyDecision
import io.github.enricof64.eri.shared.push.PushMessage
import io.github.enricof64.eri.shared.push.RecentPushes
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNotEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

class NotificationGateTest {
    private val cid = "0123456789abcdef0123456789abcdef"

    @Test fun backgroundAlwaysNotifies() {
        assertEquals(NotifyDecision.SHOW, NotificationGate.decide(cid, foreground = false, viewing = cid))
        assertEquals(NotifyDecision.SHOW, NotificationGate.decide(null, foreground = false, viewing = null))
    }

    @Test fun theConversationOnScreenIsSuppressed() {
        assertEquals(NotifyDecision.SUPPRESS, NotificationGate.decide(cid, foreground = true, viewing = cid))
    }

    @Test fun anotherScreenGetsOnlyAnInAppCue() {
        assertEquals(NotifyDecision.IN_APP, NotificationGate.decide(cid, foreground = true, viewing = "other"))
        assertEquals(NotifyDecision.IN_APP, NotificationGate.decide(cid, foreground = true, viewing = null))
    }

    @Test fun pushesWithoutAConversationAlwaysNotify() {
        assertEquals(NotifyDecision.SHOW, NotificationGate.decide(null, foreground = true, viewing = cid))
        assertEquals(NotifyDecision.SHOW, ConversationFocus().apply { setForeground(true) }.decide("brain://today"))
    }

    @Test fun conversationKeyFromLinks() {
        assertEquals(cid, NotificationGate.conversationKey("brain://chat/$cid"))
        assertEquals(cid, NotificationGate.conversationKey("brain://chat/$cid?space=ws_1"))
        assertEquals(NotificationGate.ASSIST_KEY, NotificationGate.conversationKey("brain://eri"))
        assertNull(NotificationGate.conversationKey("brain://today"))
        assertNull(NotificationGate.conversationKey(null))
    }

    @Test fun oneNotificationIdPerConversation() {
        val a = PushMessage(type = "assist", title = "a", deepLink = "brain://chat/$cid", turnId = "t1")
        val b = PushMessage(type = "assist", title = "b", deepLink = "brain://chat/$cid", turnId = "t2")
        assertEquals(NotificationGate.notificationId(a), NotificationGate.notificationId(b))
        assertEquals(NotificationGate.conversationNotificationId(cid), NotificationGate.notificationId(a))
        val other = PushMessage(type = "system", title = "c", turnId = "t3")
        assertEquals("t3".hashCode(), NotificationGate.notificationId(other))
        assertNull(NotificationGate.notificationId(PushMessage(type = "system", title = "d")))
    }

    @Test fun aCodeSessionKeepsOneNotificationAcrossTurns() {
        val sid = "s1a2b3"
        val a = PushMessage(type = "system", title = "run 1", deepLink = "brain://code/$sid", turnId = "t1")
        val b = PushMessage(type = "system", title = "run 2", deepLink = "brain://code/$sid", turnId = "t2")
        assertEquals(NotificationGate.notificationId(a), NotificationGate.notificationId(b), "turns of one session replace each other")
        assertEquals("code:$sid", NotificationGate.stampKey(a))
        assertEquals(cid, NotificationGate.stampKey(PushMessage(type = "assist", title = "x", deepLink = "brain://chat/$cid")))
        assertNull(NotificationGate.stampKey(PushMessage(type = "system", title = "x", deepLink = "brain://today")))
        // not a conversation: the foreground rules (toast / suppress) do not apply to it
        assertNull(NotificationGate.conversationKey("brain://code/$sid"))
    }

    @Test fun focusTracksTheScreenAndClearsOnOpen() {
        val f = ConversationFocus()
        val opened = mutableListOf<String>()
        f.onOpened = { opened += it }
        f.setViewing(cid)                       // not in the foreground yet: nothing to clear
        assertEquals(emptyList(), opened)
        f.setForeground(true)
        assertEquals(listOf(cid), opened)
        assertEquals(NotifyDecision.SUPPRESS, f.decide("brain://chat/$cid"))
        assertEquals(NotifyDecision.IN_APP, f.decide("brain://chat/other1"))
        f.leave("other1")                       // not the one shown: no change
        assertEquals(cid, f.viewing)
        f.leave(cid)
        assertEquals(NotifyDecision.IN_APP, f.decide("brain://chat/$cid"))
        f.setForeground(false)
        assertEquals(NotifyDecision.SHOW, f.decide("brain://chat/$cid"))
    }

    @Test fun repeatedDeliveriesAreDropped() {
        val r = RecentPushes(capacity = 2)
        val m = PushMessage(type = "assist", title = "x", notificationId = "n1")
        val key = NotificationGate.dedupeKey(m)
        assertTrue(r.firstTime(key))
        assertFalse(r.firstTime(key))
        assertTrue(r.firstTime("k2"))
        assertTrue(r.firstTime("k3"))           // n1 falls out of the window
        assertTrue(r.firstTime(key))
        assertTrue(r.firstTime(null))
        assertTrue(r.firstTime(null))
        assertNotEquals(NotificationGate.dedupeKey(PushMessage(type = "approval", turnId = "t")),
            NotificationGate.dedupeKey(PushMessage(type = "approval_result", turnId = "t")))
    }
}
