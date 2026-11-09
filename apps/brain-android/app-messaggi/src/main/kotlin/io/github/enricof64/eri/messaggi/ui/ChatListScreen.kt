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
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.Chat
import androidx.compose.material.icons.rounded.Logout
import androidx.compose.material.icons.rounded.Search
import androidx.compose.material.icons.rounded.Sms
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.FloatingActionButton
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.messaggi.R
import io.github.enricof64.eri.messaggi.domain.ChatCategory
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
 * room on the homeserver, newest message first, like the stock Messages app —
 * narrowed by [selectedCategory] (a per-account Matrix space, or `null` for
 * every room) and by the free-text search box. [rooms] itself is already
 * sorted by [io.github.enricof64.eri.messaggi.domain.RoomAccumulator.rooms];
 * this screen only filters it.
 *
 * [showCategoryChips] is false on the wide/open-Fold layout, where the
 * category picker is instead the permanent [CategoryList] rail next to this
 * screen (see MessaggiApp) — on narrow/cover screens it renders as a
 * horizontal chip row here instead.
 */
@Composable
fun ChatListScreen(
    rooms: List<ChatRoom>,
    categories: List<ChatCategory>,
    selectedCategory: String?,
    onSelectCategory: (String?) -> Unit,
    syncError: String?,
    hasSyncedOnce: Boolean,
    showCategoryChips: Boolean,
    onOpen: (ChatRoom) -> Unit,
    onSignOut: () -> Unit,
    onNewChat: () -> Unit,
    modifier: Modifier = Modifier,
) {
    val c = BrainTheme.colors
    var query by remember { mutableStateOf("") }
    val filtered = remember(rooms, selectedCategory, query) {
        rooms.filter { room ->
            (selectedCategory == null || room.categories.any { it.id == selectedCategory }) &&
                (query.isBlank() || room.matchesSearch(query))
        }
    }

    Scaffold(
        modifier = modifier.fillMaxSize(),
        containerColor = c.bg,
        // This screen already places its own status/navigation-bar padding where it wants it
        // (statusBarsPadding() on the header row, navigationBarsPadding() on the FAB below) —
        // Scaffold's own default insets would otherwise double that top/bottom gap.
        contentWindowInsets = WindowInsets(0, 0, 0, 0),
        floatingActionButton = {
            FloatingActionButton(
                onClick = onNewChat, containerColor = c.aquaContainer, contentColor = c.aqua,
                modifier = Modifier.navigationBarsPadding(),
            ) {
                Icon(Icons.Rounded.Add, contentDescription = stringResource(R.string.new_chat))
            }
        },
    ) { padding ->
        Column(Modifier.fillMaxSize().background(c.bg).padding(padding)) {
            Row(
                Modifier.fillMaxWidth().statusBarsPadding().padding(horizontal = 20.dp, vertical = 8.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text(stringResource(R.string.app_name), style = MaterialTheme.typography.titleLarge, color = c.t1, modifier = Modifier.weight(1f))
                IconButton(onClick = onSignOut) {
                    Icon(Icons.Rounded.Logout, contentDescription = stringResource(R.string.sign_out), tint = c.t3)
                }
            }
            OutlinedTextField(
                value = query, onValueChange = { query = it },
                singleLine = true,
                leadingIcon = { Icon(Icons.Rounded.Search, contentDescription = null, tint = c.t3) },
                placeholder = { Text(stringResource(R.string.search_placeholder)) },
                modifier = Modifier.fillMaxWidth().padding(horizontal = 20.dp, vertical = 4.dp),
            )
            if (showCategoryChips && categories.isNotEmpty()) {
                CategoryChipsRow(
                    categories = categories, selected = selectedCategory, onSelect = onSelectCategory,
                    modifier = Modifier.padding(top = 8.dp, bottom = 4.dp),
                )
            }
            if (syncError != null) {
                Text(
                    stringResource(R.string.sync_error, syncError), color = c.rose, style = BrainType.meta,
                    modifier = Modifier.fillMaxWidth().padding(horizontal = 20.dp, vertical = 4.dp),
                )
            }
            when {
                !hasSyncedOnce -> SyncingState()
                filtered.isEmpty() -> Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                    Text(stringResource(R.string.no_chats), color = c.t3, style = MaterialTheme.typography.bodyMedium)
                }
                else -> LazyColumn(Modifier.fillMaxSize()) {
                    items(filtered, key = { it.roomId }) { room ->
                        ChatRow(room, onClick = { onOpen(room) })
                    }
                }
            }
        }
    }
}

@Composable
private fun SyncingState() {
    val c = BrainTheme.colors
    Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
        Column(horizontalAlignment = Alignment.CenterHorizontally) {
            CircularProgressIndicator(color = c.aqua)
            Text(
                stringResource(R.string.syncing), color = c.t3, style = MaterialTheme.typography.bodyMedium,
                modifier = Modifier.padding(top = 12.dp),
            )
        }
    }
}

private fun ChatRoom.matchesSearch(query: String): Boolean {
    val q = query.trim()
    return displayName.contains(q, ignoreCase = true) || (lastMessage?.body?.contains(q, ignoreCase = true) == true)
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
                roomSubtitle(room), style = BrainType.meta, color = c.t3, maxLines = 1,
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

/** "WhatsApp · +33 6 39 98 xx xx", or just the last message when no category/account label is
 * known yet (room not seen in any account space's `m.space.child` list — e.g. right after
 * joining, or a WhatsApp community chat the bridge never links back to one login). */
private fun roomSubtitle(room: ChatRoom): String {
    val account = room.categories.firstOrNull()?.label
    val preview = room.lastMessage?.body.orEmpty()
    return if (account != null) "$account · $preview" else preview
}

private fun initialsOf(name: String): String {
    val parts = name.trim().split(" ").filter { it.isNotBlank() }
    return when {
        parts.size >= 2 -> firstGrapheme(parts[0]) + firstGrapheme(parts[1])
        parts.size == 1 -> firstTwoGraphemes(parts[0])
        else -> "?"
    }.uppercase()
}

/** The first Unicode code point of [s] as a String — plain `.first()`/`.take()` on a Kotlin
 * `Char` can split a surrogate pair (most emoji) in half, producing a broken glyph (seen in the
 * field as a garbled "A..." initial). [Character.toChars] re-assembles the code point whole. */
private fun firstGrapheme(s: String): String {
    if (s.isEmpty()) return ""
    return String(Character.toChars(s.codePointAt(0)))
}

private fun firstTwoGraphemes(s: String): String {
    if (s.isEmpty()) return ""
    val first = s.codePointAt(0)
    val firstLen = Character.charCount(first)
    if (firstLen >= s.length) return String(Character.toChars(first))
    val second = s.codePointAt(firstLen)
    return String(Character.toChars(first)) + String(Character.toChars(second))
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
