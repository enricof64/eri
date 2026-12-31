// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.messaggi.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.ui.theme.Radii
import io.github.enricof64.eri.messaggi.domain.ChatMessage
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import io.github.enricof64.eri.messaggi.resources.*

/** DESIGN.md §3 "Day separators": a pill on `s2` with caption (mono 11sp) text, e.g. "MAR 27 OTT" — there
 * were none at all before P3, and this restyle gives them the pill shape the design doc asks for
 * (plain centered text before this). */
@Composable
internal fun DaySeparatorLine(label: String) {
    val c = BrainTheme.colors
    Box(Modifier.fillMaxWidth().padding(vertical = 8.dp), contentAlignment = Alignment.Center) {
        Text(
            label.uppercase(), style = BrainType.caption, color = c.t3,
            modifier = Modifier.clip(RoundedCornerShape(Radii.pill)).background(c.s2).padding(horizontal = 12.dp, vertical = 4.dp),
        )
    }
}

/** A message bubble, or a day separator between two of them — see [buildTimelineItems]. */
internal sealed interface TimelineItem {
    val key: String
    data class Message(val message: ChatMessage) : TimelineItem {
        override val key get() = message.eventId
    }
    // Keyed on the calendar day itself (epoch day), never on the rendered [label]: two different
    // years can render the same "EEE d MMM" text (no year in it below a year ago), which made
    // LazyColumn crash with "Key was already used" on backfill deep enough to cross a year
    // boundary — a label is display text, not an identity.
    data class DaySeparator(val epochDay: Long, val label: String) : TimelineItem {
        override val key get() = "day-$epochDay"
    }
}

private val daySeparatorFormatter = DateTimeFormatter.ofPattern("EEE d MMM")
private val daySeparatorWithYearFormatter = DateTimeFormatter.ofPattern("EEE d MMM yyyy")

/** Inserts a [TimelineItem.DaySeparator] whenever the calendar day changes between two
 * consecutive (already chronological) messages — including right before the very first one, so
 * the oldest visible message is never left without its own date. */
internal fun buildTimelineItems(messages: List<ChatMessage>): List<TimelineItem> {
    val out = ArrayList<TimelineItem>(messages.size + 4)
    var lastDay: java.time.LocalDate? = null
    for (msg in messages) {
        val day = Instant.ofEpochMilli(msg.timestampMillis).atZone(ZoneId.systemDefault()).toLocalDate()
        if (day != lastDay) {
            out += TimelineItem.DaySeparator(day.toEpochDay(), dayLabel(day))
            lastDay = day
        }
        out += TimelineItem.Message(msg)
    }
    return out
}

private fun dayLabel(day: java.time.LocalDate): String {
    val today = java.time.LocalDate.now()
    return when {
        day == today -> "Oggi"
        day == today.minusDays(1) -> "Ieri"
        day.year == today.year -> daySeparatorFormatter.format(day)
        else -> daySeparatorWithYearFormatter.format(day)
    }
}

/** Whether [messages] belong to a real group chat (DESIGN.md §3's own explicit bug report:
 * "today 'Edo' appears above every message" in a 1:1). Counts DISTINCT NON-MINE senders only
 * (`mine`, see [ChatMessage]'s own doc, and a bridge/system `m.notice` is never a "sender" in
 * this sense either) — the bug this fixes was counting ALL distinct senders including the owner's
 * own account/ghost: a 1:1 WhatsApp room with the live own-ghost-attribution quirk (see
 * [io.github.enricof64.eri.messaggi.domain.RoomAccumulator.isOwnGhost]'s doc) can carry THREE
 * distinct MXIDs — the account MXID (`@alice:example.org`), one of its own ghosts, and the other party — for what is still, to
 * the owner, a conversation with exactly one other person. `> 1`, not `> 2`: a true 1:1 has exactly
 * one non-mine sender; two or more means an actual group. */
internal fun isGroupConversation(messages: List<ChatMessage>): Boolean =
    messages.asSequence().filter { !it.mine && it.msgtype != "m.notice" }.map { it.sender }.toSet().size > 1

/** Where a bubble sits inside a run of consecutive messages from the same sender (SPEC §682):
 * the run's first bubble carries the sender name, its last carries the time and the group avatar,
 * every inner corner facing the sender's side is tightened. A lone message is both first and last. */
internal data class BubbleGroupPosition(val first: Boolean = true, val last: Boolean = true) {
    companion object { val Alone = BubbleGroupPosition() }
}

/** Two messages join one group when the same person sent both, no day separator or bridge notice
 * sits between them and at most [BUBBLE_GROUP_GAP_MILLIS] passed. */
internal const val BUBBLE_GROUP_GAP_MILLIS = 5 * 60 * 1000L

private fun joinsGroup(a: ChatMessage, b: ChatMessage): Boolean =
    a.msgtype != "m.notice" && b.msgtype != "m.notice" &&
        // Own messages can come under several ghost MXIDs (see [isGroupConversation]): `mine` is the identity.
        a.mine == b.mine && (a.mine || a.sender == b.sender) &&
        b.timestampMillis - a.timestampMillis in 0..BUBBLE_GROUP_GAP_MILLIS

/** [BubbleGroupPosition] of every message in [items] (chronological, as [buildTimelineItems] returns
 * them), by `eventId`. */
internal fun bubbleGroupPositions(items: List<TimelineItem>): Map<String, BubbleGroupPosition> {
    val out = HashMap<String, BubbleGroupPosition>(items.size)
    var prev: ChatMessage? = null
    val messages = ArrayList<ChatMessage?>(items.size)
    // null stands for "a separator": it always ends a group.
    for (item in items) messages += (item as? TimelineItem.Message)?.message
    for ((i, msg) in messages.withIndex()) {
        if (msg == null) { prev = null; continue }
        val next = messages.getOrNull(i + 1)
        val first = prev == null || !joinsGroup(prev, msg)
        val last = next == null || !joinsGroup(msg, next)
        out[msg.eventId] = BubbleGroupPosition(first, last)
        prev = msg
    }
    return out
}
