// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi

import io.github.enricof64.eri.messaggi.domain.ChatMessage
import io.github.enricof64.eri.messaggi.ui.BUBBLE_GROUP_GAP_MILLIS
import io.github.enricof64.eri.messaggi.ui.BubbleGroupPosition
import io.github.enricof64.eri.messaggi.ui.TimelineItem
import io.github.enricof64.eri.messaggi.ui.bubbleGroupPositions
import kotlin.test.Test
import kotlin.test.assertEquals

/** SPEC §682: runs of consecutive messages from one sender share a group. */
class BubbleGroupingTest {
    private val minute = 60_000L
    private fun msg(id: String, sender: String, mine: Boolean, at: Long, msgtype: String = "m.text") =
        ChatMessage(eventId = id, roomId = "!r:example.org", sender = sender, senderName = sender, body = "x", timestampMillis = at, mine = mine, msgtype = msgtype)
    private fun items(vararg m: ChatMessage): List<TimelineItem> = m.map { TimelineItem.Message(it) }

    @Test fun aLoneMessageIsFirstAndLast() {
        assertEquals(mapOf("a" to BubbleGroupPosition(true, true)), bubbleGroupPositions(items(msg("a", "@x:e.org", false, 0))))
    }

    @Test fun threeInARowFormOneGroup() {
        val p = bubbleGroupPositions(items(msg("a", "@x:e.org", false, 0), msg("b", "@x:e.org", false, minute), msg("c", "@x:e.org", false, 2 * minute)))
        assertEquals(BubbleGroupPosition(true, false), p["a"])
        assertEquals(BubbleGroupPosition(false, false), p["b"])
        assertEquals(BubbleGroupPosition(false, true), p["c"])
    }

    @Test fun anotherSenderOrSideBreaksTheGroup() {
        val p = bubbleGroupPositions(items(msg("a", "@x:e.org", false, 0), msg("b", "@y:e.org", false, minute), msg("c", "@me:e.org", true, 2 * minute)))
        assertEquals(BubbleGroupPosition(true, true), p["a"])
        assertEquals(BubbleGroupPosition(true, true), p["b"])
        assertEquals(BubbleGroupPosition(true, true), p["c"])
    }

    @Test fun aLongPauseBreaksTheGroup() {
        val p = bubbleGroupPositions(items(msg("a", "@x:e.org", false, 0), msg("b", "@x:e.org", false, BUBBLE_GROUP_GAP_MILLIS + 1)))
        assertEquals(BubbleGroupPosition(true, true), p["a"])
        assertEquals(BubbleGroupPosition(true, true), p["b"])
    }

    @Test fun aDaySeparatorAndABridgeNoticeBreakTheGroup() {
        val withDay = listOf(
            TimelineItem.Message(msg("a", "@x:e.org", false, 0)),
            TimelineItem.DaySeparator(1, "Oggi"),
            TimelineItem.Message(msg("b", "@x:e.org", false, minute)),
        )
        assertEquals(BubbleGroupPosition(true, true), bubbleGroupPositions(withDay)["a"])
        assertEquals(BubbleGroupPosition(true, true), bubbleGroupPositions(withDay)["b"])
        val withNotice = bubbleGroupPositions(items(msg("a", "@x:e.org", false, 0), msg("n", "@bot:e.org", false, 1, "m.notice"), msg("b", "@x:e.org", false, minute)))
        assertEquals(BubbleGroupPosition(true, true), withNotice["a"])
        assertEquals(BubbleGroupPosition(true, true), withNotice["b"])
    }

    @Test fun myOwnGhostMxidsJoinOneGroup() {
        val p = bubbleGroupPositions(items(msg("a", "@me:e.org", true, 0), msg("b", "@me-ghost:e.org", true, minute)))
        assertEquals(BubbleGroupPosition(true, false), p["a"])
        assertEquals(BubbleGroupPosition(false, true), p["b"])
    }
}
