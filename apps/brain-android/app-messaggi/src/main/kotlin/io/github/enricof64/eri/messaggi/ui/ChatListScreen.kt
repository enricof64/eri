package io.github.enricof64.eri.messaggi.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Chat
import androidx.compose.material.icons.rounded.Logout
import androidx.compose.material.icons.rounded.Sms
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.messaggi.R
import io.github.enricof64.eri.messaggi.domain.ChatRoom
import io.github.enricof64.eri.messaggi.domain.RoomSource
import io.github.enricof64.eri.ui.components.Avatar
import io.github.enricof64.eri.ui.components.BrainBadge
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter

/**
 * The unified chat list (SPEC for this phase): every bridged WhatsApp/SMS-RCS
 * room on the homeserver, in one chronological list — newest message first,
 * like the stock Messages app. [rooms] is already filtered and sorted by
 * [io.github.enricof64.eri.messaggi.domain.RoomAccumulator.rooms].
 */
@Composable
fun ChatListScreen(rooms: List<ChatRoom>, syncError: String?, onOpen: (ChatRoom) -> Unit, onSignOut: () -> Unit) {
    val c = BrainTheme.colors
    Column(Modifier.fillMaxSize().background(c.bg)) {
        Row(
            Modifier.fillMaxWidth().padding(horizontal = 20.dp, vertical = 8.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text(stringResource(R.string.app_name), style = MaterialTheme.typography.titleLarge, color = c.t1, modifier = Modifier.weight(1f))
            IconButton(onClick = onSignOut) {
                Icon(Icons.Rounded.Logout, contentDescription = stringResource(R.string.sign_out), tint = c.t3)
            }
        }
        if (syncError != null) {
            Text(
                stringResource(R.string.sync_error, syncError), color = c.rose, style = BrainType.meta,
                modifier = Modifier.fillMaxWidth().padding(horizontal = 20.dp, vertical = 4.dp),
            )
        }
        if (rooms.isEmpty()) {
            Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                Text(stringResource(R.string.no_chats), color = c.t3, style = MaterialTheme.typography.bodyMedium)
            }
            return@Column
        }
        LazyColumn(Modifier.fillMaxSize()) {
            items(rooms, key = { it.roomId }) { room ->
                ChatRow(room, onClick = { onOpen(room) })
            }
        }
    }
}

@Composable
private fun ChatRow(room: ChatRoom, onClick: () -> Unit) {
    val c = BrainTheme.colors
    Row(
        Modifier.fillMaxWidth().clickable(onClick = onClick).padding(horizontal = 20.dp, vertical = 14.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Box {
            Avatar(initials = initialsOf(room.displayName))
            Box(
                Modifier.align(Alignment.BottomEnd).size(16.dp).background(c.bg, CircleShape),
                contentAlignment = Alignment.Center,
            ) {
                Icon(
                    sourceIcon(room.source), contentDescription = sourceLabel(room.source),
                    tint = sourceColor(room.source), modifier = Modifier.size(12.dp),
                )
            }
        }
        Column(Modifier.weight(1f)) {
            Text(room.displayName, style = BrainType.body, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
            Text(
                room.lastMessage?.body ?: "", style = BrainType.meta, color = c.t3, maxLines = 1,
                overflow = TextOverflow.Ellipsis,
            )
        }
        Column(horizontalAlignment = Alignment.End) {
            if (room.lastMessage != null) {
                Text(formatTime(room.lastMessage.timestampMillis), style = BrainType.meta, color = c.t3)
            }
            if (room.unreadCount > 0) {
                Box(Modifier.padding(top = 4.dp)) { BrainBadge(room.unreadCount) }
            }
        }
    }
    androidx.compose.material3.HorizontalDivider(
        Modifier.padding(horizontal = 20.dp), thickness = 1.dp, color = c.line,
    )
}

private fun initialsOf(name: String): String {
    val parts = name.trim().split(" ").filter { it.isNotBlank() }
    return when {
        parts.size >= 2 -> "${parts[0].first()}${parts[1].first()}".uppercase()
        parts.size == 1 && parts[0].isNotEmpty() -> parts[0].take(2).uppercase()
        else -> "?"
    }
}

private fun sourceIcon(source: RoomSource): ImageVector = when (source) {
    RoomSource.WHATSAPP -> Icons.Rounded.Chat
    RoomSource.SMS_RCS -> Icons.Rounded.Sms
    RoomSource.OTHER -> Icons.Rounded.Chat
}

@Composable
private fun sourceColor(source: RoomSource) = when (source) {
    RoomSource.WHATSAPP -> BrainTheme.colors.aqua
    RoomSource.SMS_RCS -> BrainTheme.colors.lilac
    RoomSource.OTHER -> BrainTheme.colors.t3
}

private fun sourceLabel(source: RoomSource) = when (source) {
    RoomSource.WHATSAPP -> "WhatsApp"
    RoomSource.SMS_RCS -> "SMS/RCS"
    RoomSource.OTHER -> "Chat"
}

private val timeFormatter = DateTimeFormatter.ofPattern("HH:mm")
private val dateFormatter = DateTimeFormatter.ofPattern("dd/MM")

private fun formatTime(millis: Long): String {
    val then = Instant.ofEpochMilli(millis).atZone(ZoneId.systemDefault())
    val now = java.time.ZonedDateTime.now()
    return if (then.toLocalDate() == now.toLocalDate()) timeFormatter.format(then) else dateFormatter.format(then)
}
