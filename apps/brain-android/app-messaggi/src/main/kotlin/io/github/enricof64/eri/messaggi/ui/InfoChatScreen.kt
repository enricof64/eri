// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.messaggi.ui

import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.heading
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.rounded.Group
import androidx.compose.material.icons.rounded.MarkChatRead
import androidx.compose.material.icons.rounded.MarkChatUnread
import androidx.compose.material.icons.rounded.NotificationsActive
import androidx.compose.material.icons.rounded.NotificationsOff
import androidx.compose.material.icons.rounded.PermMedia
import androidx.compose.material.icons.rounded.Person
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.messaggi.R
import io.github.enricof64.eri.messaggi.data.AvatarLoader
import io.github.enricof64.eri.messaggi.domain.ChatRoom
import io.github.enricof64.eri.messaggi.domain.MuteDuration
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.messaggi.resources.*

/**
 * "Info chat" (the owner compared this app against Element's own group-info screen and asked which
 * of its rows we could realistically add here). This is the agreed subset, for BOTH a group and a
 * 1:1: Silenzia, Segna come non letto/letto, Media/link/documenti, and whichever of
 * Partecipanti/Scheda contatto fits the room kind. Invita/Condividi/Sondaggi/Messaggi fissati are
 * deliberately NOT here — either not yet verified against this bridge (invite, pin) or not useful
 * for a single-device bridge client (share, polls) — and, per this app's own convention, there is
 * no disabled placeholder row for any of them either.
 *
 * Reached from [ConversationHost]'s title tap, which until this screen existed split by room
 * kind: a group jumped straight to [ParticipantsScreen], a 1:1 straight to the native contact
 * card. Both destinations are still exactly one tap away, just ONE level deeper now, via this
 * screen's own last row.
 *
 * Mute and mark-unread/read reuse the EXACT [MessaggiViewModel] calls the chat-list swipe tray
 * already uses ([onMute]/[onUnmute]/[onMarkUnread]/[onMarkRead], threaded down from
 * [MessaggiApp]/[WideLayout] the same way those already reach [ChatListScreen]) — never a second,
 * local copy of that logic. Same for the mute-duration picker itself: [MuteDurationMenu] is the
 * identical composable the swipe tray's own "Silenzia" button opens, made `internal` for this
 * file to reuse rather than re-implemented here.
 *
 * A plain dumb display layer, same split of responsibility [ParticipantsScreen]/[SettingsScreen]
 * already follow: [ConversationHost] resolves [room]/[isGroup]/every callback, this composable
 * only lays them out — house list-row-in-a-card style, same shape [SettingsScreen]'s own cards use.
 */
@Composable
fun InfoChatScreen(
    room: ChatRoom,
    isGroup: Boolean,
    avatars: AvatarLoader,
    onBack: () -> Unit,
    onMute: (MuteDuration) -> Unit,
    onUnmute: () -> Unit,
    /** Reuses [MessaggiViewModel.markRoomUnread] exactly — but note the one honest limit this
     * picks up by being reachable from an ALREADY-OPEN chat (every other call site is the chat
     * list, where the room is closed): [ConversationScreen]'s own dispose/`ON_STOP` handler
     * unconditionally re-marks the room read the moment it is actually left (documented there as
     * "opening a room is 'I've now seen this', same as WhatsApp auto-clearing its own equivalent
     * on open") — so this row's effect is visible while the owner stays here, but is undone by that
     * same existing logic once he backs out of the chat, exactly as if he had reopened a
     * just-marked-unread room. Not fixed here: doing so would mean changing that dispose
     * behaviour's own documented contract, out of scope for this round. */
    onMarkUnread: () -> Unit,
    onMarkRead: () -> Unit,
    onOpenMediaGallery: () -> Unit,
    /** Only ever invoked when [isGroup] is true — see the last row below. */
    onOpenParticipants: () -> Unit,
    /** Only ever invoked when [isGroup] is false — see the last row below. */
    onOpenContactCard: () -> Unit,
) {
    val c = BrainTheme.colors
    // `verticalScroll` (same as [SettingsScreen]'s own root `Column`) is not just for a tall
    // phone/Fold-cover screen to fit everything — it is what makes this WHOLE screen hit-testable.
    // This layer sits in a `Box` on top of the still-mounted `ConversationScreen` (see
    // [ConversationHost]'s own `showInfoChat` doc): without a pointer-consuming modifier
    // spanning the full size, Compose would let a tap anywhere this `Column`'s own children do
    // NOT cover (the header row outside the back button, every margin, all the space below the
    // card) fall straight through to the composer/header buttons underneath — exactly the "Info
    // chat looks open but I tapped and sent a message" bug a `LazyColumn`-backed screen like
    // [ParticipantsScreen] never has (it is always scrollable, hence always fully hit-tested).
    Column(
        Modifier.fillMaxSize().background(c.bg).statusBarsPadding()
            .verticalScroll(rememberScrollState()).navigationBarsPadding(),
    ) {
        Row(Modifier.heightIn(min = 56.dp).padding(horizontal = 8.dp), verticalAlignment = Alignment.CenterVertically) {
            IconButton(onClick = onBack) {
                Icon(Icons.AutoMirrored.Rounded.ArrowBack, stringResource(Res.string.back), tint = c.t1, modifier = Modifier.size(22.dp))
            }
        }
        Text(
            stringResource(Res.string.info_chat_title), style = BrainType.screenTitle, color = c.t1,
            modifier = Modifier.padding(start = 20.dp, end = 20.dp, top = 2.dp, bottom = 16.dp).semantics { heading() },
        )
        // The avatar + room name "card header" (spec point 1) — centered, same `ChatAvatar` loader
        // every other person/room row in this app already uses, just larger (88dp, this screen's
        // own hero size — every other call site in the app stays at 44dp).
        Column(Modifier.fillMaxWidth().padding(bottom = 24.dp), horizontalAlignment = Alignment.CenterHorizontally) {
            ChatAvatar(
                displayName = room.displayName, avatarMxc = room.avatarMxc, phoneCandidate = room.contactPhoneCandidate,
                avatars = avatars, size = 88.dp, badgeBorderColor = c.bg,
            )
            Text(
                room.displayName, color = c.t1, style = BrainType.cardTitle, maxLines = 2, overflow = TextOverflow.Ellipsis,
                textAlign = TextAlign.Center,
                modifier = Modifier.padding(top = 10.dp, start = 24.dp, end = 24.dp),
            )
        }
        val shape = RoundedCornerShape(22.dp)
        Column(
            Modifier.padding(horizontal = 16.dp).fillMaxWidth().clip(shape).background(c.s1).border(1.dp, c.line, shape)
                .padding(horizontal = 16.dp, vertical = 4.dp),
        ) {
            if (room.muted) {
                InfoChatRow(Icons.Rounded.NotificationsActive, stringResource(Res.string.action_unmute), onClick = onUnmute)
            } else {
                // Same anchored-`DropdownMenu` pattern [SwipeableListaRow] already uses for the
                // identical picker — see [MuteDurationMenu]'s own doc on why it is shared, not
                // copied.
                var muteMenuOpen by remember { mutableStateOf(false) }
                Box {
                    InfoChatRow(Icons.Rounded.NotificationsOff, stringResource(Res.string.action_mute), onClick = { muteMenuOpen = true })
                    MuteDurationMenu(
                        expanded = muteMenuOpen, onDismiss = { muteMenuOpen = false },
                        onSelect = { duration -> muteMenuOpen = false; onMute(duration) },
                    )
                }
            }
            // [ChatRoom.showsAsUnread] — same toggle condition [SwipeableListaRow]'s own
            // mark-unread action already uses, see that row's doc.
            if (room.showsAsUnread) {
                InfoChatRow(Icons.Rounded.MarkChatRead, stringResource(Res.string.action_mark_read), onClick = onMarkRead)
            } else {
                InfoChatRow(Icons.Rounded.MarkChatUnread, stringResource(Res.string.action_mark_unread), onClick = onMarkUnread)
            }
            InfoChatRow(Icons.Rounded.PermMedia, stringResource(Res.string.media_gallery_title), onClick = onOpenMediaGallery)
            // Last row, no divider below it — whichever of the two still-distinct destinations
            // fits this room kind (see this function's own doc on why both survive as one tap
            // further rather than disappearing).
            if (isGroup) {
                InfoChatRow(Icons.Rounded.Group, stringResource(Res.string.participants_title), onClick = onOpenParticipants, divider = false)
            } else {
                InfoChatRow(Icons.Rounded.Person, stringResource(Res.string.info_chat_contact_card), onClick = onOpenContactCard, divider = false)
            }
        }
    }
}

/** One tappable row of the card above: a 20dp icon (t2), body-styled title, full-row click target
 * — same visual language as [SettingsScreen]'s own `SettingsInfoRow`, just clickable (that one
 * never is) and without its secondary value line, which nothing here needs. */
@Composable
private fun InfoChatRow(icon: ImageVector, title: String, onClick: () -> Unit, divider: Boolean = true) {
    val c = BrainTheme.colors
    Column(Modifier.fillMaxWidth().clickable(onClick = onClick)) {
        Row(
            Modifier.fillMaxWidth().padding(vertical = 14.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            Icon(icon, null, tint = c.t2, modifier = Modifier.size(20.dp))
            Text(title, style = BrainType.body, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
        }
        if (divider) Box(Modifier.fillMaxWidth().height(1.dp).background(c.line))
    }
}
