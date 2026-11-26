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
import io.github.enricof64.eri.messaggi.domain.ChatMessage
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import io.github.enricof64.eri.messaggi.resources.*

/** DESIGN.md §3 "Day separators": a pill on `s2` with mono 10.5sp text, e.g. "MAR 27 OTT" — there
 * were none at all before P3, and this restyle gives them the pill shape the design doc asks for
 * (plain centered text before this). */
@Composable
internal fun DaySeparatorLine(label: String) {
    val c = BrainTheme.colors
    Box(Modifier.fillMaxWidth().padding(vertical = 8.dp), contentAlignment = Alignment.Center) {
        Text(
            label.uppercase(), style = BrainType.mono.copy(fontSize = 10.5.sp), color = c.t3,
            modifier = Modifier.clip(RoundedCornerShape(50)).background(c.s2).padding(horizontal = 12.dp, vertical = 4.dp),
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
 * this sense either) — the bug this fixes was counting ALL distinct senders including Enrico's
 * own account/ghost: a 1:1 WhatsApp room with the live own-ghost-attribution quirk (see
 * [io.github.enricof64.eri.messaggi.domain.RoomAccumulator.isOwnGhost]'s doc) can carry THREE
 * distinct MXIDs — `@enrico`, one of his own ghosts, and the other party — for what is still, to
 * Enrico, a conversation with exactly one other person. `> 1`, not `> 2`: a true 1:1 has exactly
 * one non-mine sender; two or more means an actual group. */
internal fun isGroupConversation(messages: List<ChatMessage>): Boolean =
    messages.asSequence().filter { !it.mine && it.msgtype != "m.notice" }.map { it.sender }.toSet().size > 1
