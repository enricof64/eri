package io.github.enricof64.eri.messaggi.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.rounded.Send
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.runtime.snapshotFlow
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontStyle
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.messaggi.R
import io.github.enricof64.eri.messaggi.domain.ChatMessage
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import kotlinx.coroutines.flow.distinctUntilChanged

/**
 * One conversation: history (oldest first), a «load older» trigger when the
 * list is scrolled to the top, and a composer that sends plain text. New
 * messages arrive on their own from the sync loop (ERI Messaggi's single
 * source of truth — see MatrixSyncEngine).
 *
 * [ChatMessage.mine] drives which side a bubble sits on, and is correct for current messages —
 * see [ChatMessage]'s own doc on double-puppeting. A day separator is inserted between any two
 * consecutive messages on different calendar days; a group chat (more than one non-mine sender
 * seen in [messages]) also colours each sender's name consistently (P3 punch list point 6).
 *
 * The list is laid out with `reverseLayout = true` (newest item at index 0, drawn at the
 * bottom) — the standard chat-UI layout, and not just a style choice: a normal top-to-bottom
 * `LazyColumn` keeps whatever is at index 0 pinned by its key, which here is the topmost day
 * separator whenever the conversation fits on screen or Enrico is scrolled to the top. Backfilled
 * pages from the *same calendar day* as the oldest known message get inserted *between* that
 * separator and the existing messages without moving it — so the view stayed pinned to the top
 * (verified against the actual bug: opening a long, busy group landed on the oldest *visible*
 * day instead of the latest message, and scrolling up jumped by a whole page at a time). With
 * `reverseLayout`, index 0 is the newest message and never moves when older pages are appended
 * at higher indices, so the bottom anchor is stable by construction, not by any trigger logic
 * here having to fight for it.
 */
@Composable
fun ConversationScreen(
    title: String,
    messages: List<ChatMessage>,
    sending: Boolean,
    error: String?,
    onBack: () -> Unit,
    onSend: (String) -> Unit,
    onLoadOlder: () -> Unit,
) {
    val c = BrainTheme.colors
    val listState = rememberLazyListState()
    var draft by remember { mutableStateOf("") }
    // A bridge/system notice (see msgtype == "m.notice" below) is never rendered as a named
    // bubble, but its sender would still inflate this count if it were included — excluded so a
    // stray notice never misclassifies a real 1:1 DM as a group.
    val isGroup = remember(messages) { messages.filter { it.msgtype != "m.notice" }.mapTo(mutableSetOf()) { it.sender }.size > 2 }
    val timelineItems = remember(messages) { buildTimelineItems(messages) }
    // Newest-first, to match `reverseLayout = true` below (a plain `List.asReversed()` view, not
    // a copy — cheap even for a long history).
    val reversedTimelineItems = remember(timelineItems) { timelineItems.asReversed() }

    // Scroll to the newest message (index 0, under `reverseLayout`) only when Enrico is already
    // close to it (within 2 items) or the new message is his own — otherwise it is the whole
    // point of point 3 (scrolling up into old history) made unusable: any message from anyone,
    // anywhere in a busy group, would yank the view straight back down mid-read. No separate
    // "first jump" case is needed: a freshly `remember`'d `LazyListState` already starts at index
    // 0, which is the bottom under `reverseLayout` — a brand new conversation opens already
    // anchored there.
    LaunchedEffect(messages.lastOrNull()?.eventId) {
        if (timelineItems.isEmpty()) return@LaunchedEffect
        if (listState.firstVisibleItemIndex <= 2 || messages.last().mine) listState.animateScrollToItem(0)
    }
    // `firstVisibleItemIndex` alone never fires again once the first (short) page already fits
    // on screen without scrolling — verified live against a group with thousands of real
    // messages but a first `/sync` page of only a handful: the index just stays 0 and
    // `onLoadOlder` was never called again.
    //
    // This reads `listState.layoutInfo`/`canScrollForward` directly, not a locally `remember`'d
    // list: this `LaunchedEffect` is keyed on `listState` itself, which never changes identity
    // for the life of this screen, so it only ever *launches* once — reading any other local
    // `val` here (e.g. `timelineItems`) would freeze it at whatever that `val` happened to be at
    // that single launch (here: still empty, before the first messages had loaded). Reading
    // through `listState` instead sees its live, current state on every recomposition.
    // `canScrollForward` (not `canScrollBackward`): under `reverseLayout`, index increases from
    // the bottom (newest) toward the top (oldest), so "forward" is toward older content — `!
    // canScrollForward` means the oldest loaded message is fully in view, i.e. time to fetch more.
    //
    // Keyed on the live item COUNT, not a plain "am I at the oldest edge" boolean: a boolean can
    // stay `true` across several consecutive prepends (a backfilled page from the very same
    // calendar day as what was already the oldest known message does not move that edge) —
    // `distinctUntilChanged` would then never re-emit and backfill would silently stall. The item
    // count strictly grows with every successful prepend, so it is always a new value to react to
    // for as long as there is still history to fetch.
    val loadOlder = rememberUpdatedState(onLoadOlder)
    LaunchedEffect(listState) {
        snapshotFlow { listState.layoutInfo.totalItemsCount.takeIf { it > 0 && !listState.canScrollForward } }
            .distinctUntilChanged()
            .collect { stillAtOldestEdge -> if (stillAtOldestEdge != null) loadOlder.value() }
    }

    Column(Modifier.fillMaxSize().background(c.bg)) {
        Row(
            Modifier.fillMaxWidth().statusBarsPadding().padding(horizontal = 8.dp, vertical = 8.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            IconButton(onClick = onBack) {
                Icon(Icons.AutoMirrored.Rounded.ArrowBack, contentDescription = stringResource(R.string.back), tint = c.t1)
            }
            Text(title, style = MaterialTheme.typography.titleMedium, color = c.t1, modifier = Modifier.padding(start = 4.dp))
        }

        LazyColumn(
            Modifier.weight(1f).fillMaxWidth(), state = listState, reverseLayout = true,
            contentPadding = androidx.compose.foundation.layout.PaddingValues(vertical = 8.dp),
        ) {
            items(reversedTimelineItems, key = { it.key }) { item ->
                when (item) {
                    is TimelineItem.DaySeparator -> DaySeparatorLine(item.label)
                    is TimelineItem.Message -> MessageBubble(item.message, showSenderColor = isGroup)
                }
            }
        }

        if (error != null) {
            Text(error, color = c.rose, style = BrainType.meta, modifier = Modifier.padding(horizontal = 16.dp, vertical = 4.dp))
        }

        Row(
            Modifier.fillMaxWidth().navigationBarsPadding().imePadding().padding(horizontal = 12.dp, vertical = 8.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            OutlinedTextField(
                value = draft, onValueChange = { draft = it },
                placeholder = { Text(stringResource(R.string.message_hint)) },
                modifier = Modifier.weight(1f),
                maxLines = 4,
            )
            IconButton(
                onClick = { if (draft.isNotBlank() && !sending) { onSend(draft); draft = "" } },
                enabled = draft.isNotBlank() && !sending,
            ) {
                Icon(Icons.Rounded.Send, contentDescription = stringResource(R.string.send), tint = c.aqua)
            }
        }
    }
}

@Composable
private fun MessageBubble(msg: ChatMessage, showSenderColor: Boolean) {
    if (msg.msgtype == "m.notice") {
        NoticeLine(msg.body)
        return
    }
    val c = BrainTheme.colors
    val bg = if (msg.mine) c.aquaContainer else c.s2
    val align = if (msg.mine) Alignment.End else Alignment.Start
    val text = displayBody(msg)
    Column(Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 4.dp), horizontalAlignment = align) {
        if (!msg.mine) {
            val nameColor = if (showSenderColor) senderColor(msg.sender) else c.t3
            Text(msg.senderName, style = BrainType.meta, color = nameColor, modifier = Modifier.padding(bottom = 2.dp, start = 4.dp))
        }
        Box(
            Modifier.widthIn(max = 280.dp).clip(RoundedCornerShape(16.dp)).background(bg)
                .padding(horizontal = 12.dp, vertical = 8.dp),
        ) {
            Column {
                Text(text, color = c.t1, style = BrainType.body)
                Row(horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                    if (msg.edited) {
                        Text(stringResource(R.string.edited_suffix), color = c.t3, style = BrainType.meta)
                    }
                    Text(bubbleTimeFormatter.format(Instant.ofEpochMilli(msg.timestampMillis).atZone(ZoneId.systemDefault())), color = c.t3, style = BrainType.meta)
                }
            }
        }
    }
}

/** A bridge/system line (e.g. "Failed to bridge photo"): centered, grey, never a chat bubble —
 * it did not come from either side of the conversation. */
@Composable
private fun NoticeLine(body: String) {
    val c = BrainTheme.colors
    Box(Modifier.fillMaxWidth().padding(horizontal = 24.dp, vertical = 4.dp), contentAlignment = Alignment.Center) {
        Text(body, color = c.t3, style = BrainType.meta, fontStyle = FontStyle.Italic)
    }
}

/** "Oggi" / "Ieri" / "lun 3 nov" between two messages on different calendar days (P3 punch list
 * point 6) — there were none at all before, so a long conversation read as one undifferentiated
 * wall of bubbles. */
@Composable
private fun DaySeparatorLine(label: String) {
    val c = BrainTheme.colors
    Box(Modifier.fillMaxWidth().padding(vertical = 8.dp), contentAlignment = Alignment.Center) {
        Text(label, color = c.t3, style = BrainType.meta)
    }
}

/** A message bubble, or a day separator between two of them — see [buildTimelineItems]. */
private sealed interface TimelineItem {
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
private fun buildTimelineItems(messages: List<ChatMessage>): List<TimelineItem> {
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

/** One of 4 accent colours from the palette, picked by a stable hash of the sender's own MXID —
 * same sender, same colour, every time this room is open, with no per-room bookkeeping needed. */
@Composable
private fun senderColor(sender: String): androidx.compose.ui.graphics.Color {
    val c = BrainTheme.colors
    val palette = listOf(c.amber, c.lilac, c.aqua, c.rose)
    return palette[(sender.hashCode().and(Int.MAX_VALUE)) % palette.size]
}

private val bubbleTimeFormatter = DateTimeFormatter.ofPattern("HH:mm")

/** No inline media rendering yet (SPEC for this phase) — a photo/video/voice/file message shows a
 * short labelled placeholder instead of an empty-looking bubble or a raw filename. */
@Composable
private fun displayBody(msg: ChatMessage): String = when (msg.msgtype) {
    "m.image" -> stringResource(R.string.media_photo)
    "m.video" -> stringResource(R.string.media_video)
    "m.audio" -> stringResource(R.string.media_voice)
    "m.file" -> if (msg.body.isNotBlank()) "📎 ${msg.body}" else stringResource(R.string.media_file)
    else -> msg.body
}
