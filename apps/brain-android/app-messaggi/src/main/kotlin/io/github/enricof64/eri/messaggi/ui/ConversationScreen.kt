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
import androidx.compose.runtime.setValue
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

/**
 * One conversation: history (oldest first), a «load older» trigger when the
 * list is scrolled to the top, and a composer that sends plain text. New
 * messages arrive on their own from the sync loop (ERI Messaggi's single
 * source of truth — see MatrixSyncEngine).
 *
 * [ChatMessage.mine] drives which side a bubble sits on: it is `true` only
 * for messages sent *through this app* until double-puppeting is enabled on
 * the bridges server-side (see [ChatMessage]'s own doc) — a message Enrico
 * sent from his phone will show up on the left, as if from someone else,
 * until then. That is a known, server-side limit, not a bug in this screen.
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

    LaunchedEffect(messages.size) {
        if (messages.isNotEmpty()) listState.animateScrollToItem(messages.lastIndex)
    }
    LaunchedEffect(listState.firstVisibleItemIndex) {
        if (messages.isNotEmpty() && listState.firstVisibleItemIndex <= 1) onLoadOlder()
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

        LazyColumn(Modifier.weight(1f).fillMaxWidth(), state = listState, contentPadding = androidx.compose.foundation.layout.PaddingValues(vertical = 8.dp)) {
            items(messages, key = { it.eventId }) { msg -> MessageBubble(msg) }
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
private fun MessageBubble(msg: ChatMessage) {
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
            Text(msg.senderName, style = BrainType.meta, color = c.t3, modifier = Modifier.padding(bottom = 2.dp, start = 4.dp))
        }
        Box(
            Modifier.widthIn(max = 280.dp).clip(RoundedCornerShape(16.dp)).background(bg)
                .padding(horizontal = 12.dp, vertical = 8.dp),
        ) {
            Column {
                Text(text, color = c.t1, style = BrainType.body)
                if (msg.edited) {
                    Text(stringResource(R.string.edited_suffix), color = c.t3, style = BrainType.meta)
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
