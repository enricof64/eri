// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.messaggi.ui

import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.heading
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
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
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.messaggi.R
import io.github.enricof64.eri.messaggi.data.AvatarLoader
import io.github.enricof64.eri.messaggi.domain.RoomMention
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Radii
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.messaggi.resources.*

/**
 * "Partecipanti" (feature request: tapping a GROUP room's title did nothing — the owner wanted the
 * same thing WhatsApp itself offers, a plain member list). Full-screen, same visual shape as
 * [SettingsScreen] (back arrow + title row) — this app has no bottom-sheet/dialog convention for
 * a secondary screen that isn't tied to one specific message (unlike [ImageViewerDialog]/
 * [VideoPlayerDialog], which ARE dialogs precisely because they overlay one bubble, not the whole
 * screen), so a new one is not introduced just for this. Originally reached directly from a
 * group's title tap; now one tap further in, via "Info chat"'s own "Partecipanti" row (see
 * [InfoChatScreen]'s own doc on why that screen subsumed the direct tap). Presented by
 * [ConversationHost] as a plain layer drawn on top of the still-mounted [ConversationScreen],
 * nested ABOVE "Info chat" itself when open (see that host's own `showParticipants` doc for why
 * NOT the app's `OverlayRoute` mechanism), never through this module's own navigation state.
 *
 * [participants] is whatever [io.github.enricof64.eri.messaggi.domain.RoomAccumulator.membersFor]
 * resolved for the room at the moment this screen opened — same plain-function, non-reactive read
 * the composer's own "@" mention dropdown already accepts as an honest limit (see
 * [ConversationHost]'s own doc on `roomMembers`): a membership change while this screen is open is
 * simply not picked up until it is reopened, not worth a dedicated `StateFlow` for a list the owner
 * only glances at occasionally.
 *
 * [phoneCandidateFor] mirrors [io.github.enricof64.eri.messaggi.domain.ChatRoom.contactPhoneCandidate]
 * but per-member rather than per-room (see
 * [io.github.enricof64.eri.messaggi.domain.RoomAccumulator.memberPhoneCandidate]'s own doc) — a
 * row with no candidate still shows (name + avatar), it is simply not tappable, the exact same
 * `enabled = ... != null` pattern [ConversationHost]'s own title-tap wiring already uses for a
 * 1:1 with no resolvable number.
 */
@Composable
fun ParticipantsScreen(
    title: String,
    participants: List<RoomMention>,
    phoneCandidateFor: (RoomMention) -> String?,
    avatars: AvatarLoader,
    onBack: () -> Unit,
    onParticipantClick: (RoomMention) -> Unit,
) {
    val c = BrainTheme.colors
    Column(Modifier.fillMaxSize().background(c.bg).statusBarsPadding()) {
        Row(Modifier.heightIn(min = 56.dp).padding(horizontal = 8.dp), verticalAlignment = Alignment.CenterVertically) {
            IconButton(onClick = onBack) {
                Icon(Icons.AutoMirrored.Rounded.ArrowBack, stringResource(Res.string.back), tint = c.t1, modifier = Modifier.size(22.dp))
            }
        }
        Text(
            stringResource(Res.string.participants_title), style = BrainType.screenTitle, color = c.t1,
            modifier = Modifier.padding(start = 20.dp, end = 20.dp, top = 2.dp, bottom = 4.dp).semantics { heading() },
        )
        Text(
            title, color = c.t3, style = BrainType.meta, maxLines = 1, overflow = TextOverflow.Ellipsis,
            modifier = Modifier.padding(start = 20.dp, end = 20.dp, bottom = 12.dp),
        )
        LazyColumn(Modifier.fillMaxSize().navigationBarsPadding()) {
            items(participants, key = { it.userId }) { member ->
                val phoneCandidate = phoneCandidateFor(member)
                ParticipantRow(
                    member = member, phoneCandidate = phoneCandidate, avatars = avatars,
                    modifier = Modifier.padding(horizontal = 20.dp, vertical = 3.dp),
                    onClick = { onParticipantClick(member) },
                )
            }
        }
    }
}

/** One row: avatar (same [ChatAvatar] loader every person-row in this app already uses — see its
 * own doc), display name, and — unlike [MentionSuggestions]'s dense dropdown row, which
 * deliberately skips it (see that composable's own doc on why) — the Android-contacts-photo
 * fallback IS wanted here: a full-screen list the owner actually looks at benefits from a real
 * photo, and there is no per-keystroke cost to worry about on a screen that loads its member list
 * once. */
@Composable
private fun ParticipantRow(
    member: RoomMention,
    phoneCandidate: String?,
    avatars: AvatarLoader,
    modifier: Modifier = Modifier,
    onClick: () -> Unit,
) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(Radii.tile)
    Row(
        modifier.fillMaxWidth().heightIn(min = 56.dp)
            .clip(shape).background(c.s1).border(1.dp, c.line, shape)
            .clickable(enabled = phoneCandidate != null, onClick = onClick).padding(horizontal = 16.dp, vertical = 10.dp),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        ChatAvatar(
            displayName = member.displayName, avatarMxc = member.avatarMxc, phoneCandidate = phoneCandidate,
            avatars = avatars, size = 44.dp, badgeBorderColor = c.s1,
        )
        Text(
            member.displayName, color = c.t1, style = BrainType.body, maxLines = 1, overflow = TextOverflow.Ellipsis,
            modifier = Modifier.weight(1f),
        )
    }
}
