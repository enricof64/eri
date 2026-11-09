package io.github.enricof64.eri.messaggi.ui

import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.background
import androidx.compose.foundation.combinedClickable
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
import androidx.compose.material.icons.rounded.Forum
import androidx.compose.material.icons.rounded.Logout
import androidx.compose.material.icons.rounded.PushPin
import androidx.compose.material.icons.rounded.Search
import androidx.compose.material.icons.rounded.Textsms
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
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.messaggi.R
import io.github.enricof64.eri.messaggi.data.AvatarLoader
import io.github.enricof64.eri.messaggi.domain.ChatCategory
import io.github.enricof64.eri.messaggi.domain.ChatRoom
import io.github.enricof64.eri.messaggi.domain.RoomSource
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
    avatars: AvatarLoader,
    /** Long-press a row to pin/unpin it (P3 feedback point 2) — toggles [ChatRoom.pinned]. */
    onTogglePin: (ChatRoom) -> Unit,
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
                        ChatRow(room, avatars, onClick = { onOpen(room) }, onLongPress = { onTogglePin(room) })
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

@OptIn(ExperimentalFoundationApi::class)
@Composable
private fun ChatRow(room: ChatRoom, avatars: AvatarLoader, onClick: () -> Unit, onLongPress: () -> Unit) {
    val c = BrainTheme.colors
    Row(
        Modifier.fillMaxWidth().combinedClickable(onClick = onClick, onLongClick = onLongPress)
            .padding(horizontal = 20.dp, vertical = 14.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Box {
            ChatAvatar(room.displayName, room.avatarMxc, room.contactPhoneCandidate, avatars)
            val presentation = sourcePresentation(room.source)
            Box(
                Modifier.align(Alignment.BottomEnd).size(16.dp).background(c.bg, CircleShape),
                contentAlignment = Alignment.Center,
            ) {
                Icon(presentation.icon, contentDescription = presentation.label, tint = presentation.color, modifier = Modifier.size(12.dp))
            }
        }
        Column(Modifier.weight(1f)) {
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                if (room.pinned) {
                    Icon(Icons.Rounded.PushPin, contentDescription = stringResource(R.string.chat_pinned), tint = c.t3, modifier = Modifier.size(14.dp))
                }
                Text(room.displayName, style = BrainType.body, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
            }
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
 * joining, or a WhatsApp community chat the bridge never links back to one login). A media
 * message (P1: image/video/audio/location) previews as "📷 Foto" etc rather than its own — often
 * empty, see [ChatMessage]'s doc — raw body, same label [mediaPreviewText] shows on the bubble
 * itself. */
@Composable
private fun roomSubtitle(room: ChatRoom): String {
    val account = room.categories.firstOrNull()?.label
    val last = room.lastMessage
    val preview = when {
        last == null -> ""
        last.msgtype == "m.text" || last.msgtype == "m.notice" -> last.body
        else -> mediaPreviewText(last)
    }
    return if (account != null) "$account · $preview" else preview
}

internal fun initialsOf(name: String): String {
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

/** Icon + accent colour + label for one [ChatRow]'s little source badge (P3 feedback point 3:
 * "a different badge per source, not a generic one"). One bundle, one place: adding a future
 * bridge (Instagram, Telegram, ...) is one new [RoomSource] value plus one new branch here —
 * nothing else in the UI needs to change. [icon] is deliberately NOT the real WhatsApp logo (a
 * registered mark): Material Icons Extended — already a project dependency, see build.gradle.kts
 * — has no neutral brand glyph for it, and vendoring a third-party asset (even an open one) would
 * need a THIRD_PARTY_NOTICES row and trips the repo's licence-check CI job for no real gain here;
 * [Icons.Rounded.Chat]/[Icons.Rounded.Textsms]/[Icons.Rounded.Forum] are three genuinely different
 * silhouettes (filled bubble / bubble-with-dots / double bubble), each already standard shorthand
 * for "chat"/"SMS"/"other messaging" in countless open-source apps, which is exactly the kind of
 * generic equivalent asked for instead of the proprietary mark. */
internal data class SourcePresentation(val icon: ImageVector, val color: Color, val label: String)

@Composable
internal fun sourcePresentation(source: RoomSource): SourcePresentation {
    val c = BrainTheme.colors
    return when (source) {
        RoomSource.WHATSAPP -> SourcePresentation(Icons.Rounded.Chat, c.aqua, "WhatsApp")
        RoomSource.SMS_RCS -> SourcePresentation(Icons.Rounded.Textsms, c.lilac, "SMS/RCS")
        RoomSource.OTHER -> SourcePresentation(Icons.Rounded.Forum, c.t3, "Chat")
    }
}

private val timeFormatter = DateTimeFormatter.ofPattern("HH:mm")
private val dateFormatter = DateTimeFormatter.ofPattern("dd/MM")

private fun formatTime(millis: Long): String {
    val then = Instant.ofEpochMilli(millis).atZone(ZoneId.systemDefault())
    val now = java.time.ZonedDateTime.now()
    return if (then.toLocalDate() == now.toLocalDate()) timeFormatter.format(then) else dateFormatter.format(then)
}
