// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.messaggi.ui

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.messaggi.data.AvatarLoader
import io.github.enricof64.eri.messaggi.domain.ComposerChannel
import io.github.enricof64.eri.messaggi.domain.RoomMention
import io.github.enricof64.eri.ui.components.MessagingApp
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Radii
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.messaggi.resources.*

/** Bug fix (FIX 5): whether the composer's trailing button should be "Send" (and enabled) rather
 * than the mic — pulled out as a plain function, not inlined at its two call sites, so the core
 * behavioural change ("a staged photo with an empty draft is still a real send, same as
 * WhatsApp — it is no longer true that an empty draft always means 'nothing to send'") is
 * unit-testable without Compose, and so the two call sites (the mic-vs-send branch, the Send
 * button's own `enabled`) can never drift apart on the same question. */
internal fun canSendComposer(draft: String, stagedAttachment: StagedAttachment?): Boolean =
    draft.isNotBlank() || stagedAttachment != null

/** At most this many suggestions in the "@" autocomplete dropdown (feature request) — a group
 * rarely has more than a handful of members worth scrolling through for this, and capping it
 * keeps the dropdown from pushing the composer itself off-screen on a small phone. */
internal const val MENTION_SUGGESTION_LIMIT = 5

/** The trailing "@query" token at the END of [text] — e.g. `"Ciao @mar"` -> `"mar"`,
 * `"Ciao @"` -> `""`, `"Ciao"` -> `null`, `"mario@example.com"` -> `null` (an "@" preceded by a
 * non-whitespace, non-start character is not a mention trigger — the same convention WhatsApp's
 * own client and Element both use). Drives the composer's "@" mention autocomplete (feature
 * request: ERI Messaggi had zero mention support before this). Matched ONLY at the END of
 * [text], never mid-string: this composer's draft is a plain `String` via a `BasicTextField`, not
 * a `TextFieldValue` with a tracked cursor position (see [ConversationScreen]'s own `draft`
 * declaration) — covering every possible cursor position would need migrating that whole field,
 * a much larger change than this feature needs for the overwhelmingly common case of typing a
 * mention as the very next thing. A pure function, unit-testable without Compose. */
internal fun trailingMentionQuery(text: String): String? {
    val at = text.lastIndexOf('@')
    if (at < 0) return null
    if (at > 0 && !text[at - 1].isWhitespace()) return null
    val query = text.substring(at + 1)
    if (query.any { it.isWhitespace() }) return null
    return query
}

/** The subset of [tracked] (every [RoomMention] the composer's autocomplete has inserted into the
 * draft SO FAR — see [ConversationScreen]'s own `selectedMentions` doc) whose own "@" text is
 * still actually present in [text] right now — called right before a send, never trusting
 * [tracked] blindly: the owner can select a suggestion and then simply backspace over it (or the
 * whole draft) before hitting send, and a stale mention must never reach
 * [io.github.enricof64.eri.messaggi.data.MatrixSyncEngine.send] with nothing left in the body to
 * back it (an `m.mentions.user_ids` entry/pill for a name that is not actually in the message
 * would be, at best, confusing, and mautrix-whatsapp's own outbound conversion needs the pill to
 * actually be there to produce a real WhatsApp mention at all — see
 * [io.github.enricof64.eri.messaggi.data.mentionMessageContent]'s own doc). A pure function,
 * unit-testable without Compose. */
internal fun activeMentions(text: String, tracked: List<RoomMention>): List<RoomMention> =
    tracked.filter { text.contains("@${it.displayName}") }

/** The "@" autocomplete dropdown itself (feature request) — a plain `Column` of rows right above
 * the composer, DESIGN.md's own established "no new colours" rule: `s2`/`t1`/`line2`, the exact
 * same tokens [SendWithChip] right below already uses for its own pill, nothing invented for this
 * feature. Both themes work for free — every colour here comes from [BrainTheme.colors], which is
 * already theme-aware.
 *
 * [avatars] is the SAME [AvatarLoader] [ConversationScreen] threads to [ChatHeader]/
 * [FoldChatHeader] (bug fix: "when I tag someone, can I also see their photo?" — this
 * dropdown used to render a bare name, no [ChatAvatar] at all, unlike every other person-row in
 * this app). `null` only on [PendingComposeHost]'s "no room yet" screen (same guard
 * [ChatHeader]/[FoldChatHeader] already use for the exact same reason) — [roomMembers] is always
 * empty there too, so this row never actually shows with no loader to feed it; the guard is just
 * defensive, not a case ever hit live. No [ChatAvatar.phoneCandidate] here: a member's phone
 * candidate IS resolvable now (see [io.github.enricof64.eri.messaggi.domain.RoomAccumulator.memberPhoneCandidate],
 * added for the "Partecipanti" screen), but this dense autocomplete row still skips the
 * Android-contacts-photo fallback on purpose — it would mean a synchronous contacts query per
 * keystroke while typing "@", for a dropdown the bridge avatar/initials already serve well
 * enough. Sized [MENTION_AVATAR_SIZE],
 * smaller than the 38-42dp header/bubble avatars: a dense, scannable dropdown row, not a header. */
@Composable
internal fun MentionSuggestions(candidates: List<RoomMention>, avatars: AvatarLoader?, onSelect: (RoomMention) -> Unit) {
    val c = BrainTheme.colors
    Column(
        Modifier.fillMaxWidth().padding(horizontal = 12.dp)
            .clip(RoundedCornerShape(Radii.field)).background(c.s2)
            .border(BorderStroke(1.dp, c.line2), RoundedCornerShape(Radii.field)),
    ) {
        candidates.forEach { member ->
            Row(
                Modifier.fillMaxWidth().clickable { onSelect(member) }.padding(horizontal = 14.dp, vertical = 10.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                if (avatars != null) {
                    ChatAvatar(
                        displayName = member.displayName, avatarMxc = member.avatarMxc, phoneCandidate = null,
                        avatars = avatars, size = MENTION_AVATAR_SIZE, badgeBorderColor = c.s2,
                    )
                }
                Text(member.displayName, color = c.t1, style = BrainType.body)
            }
        }
    }
}

/** Dense-dropdown-row avatar size (see [MentionSuggestions]'s own doc) — smaller than every
 * header/bubble [ChatAvatar] (38-48dp across this screen and [ChatListScreen]), closer to the
 * compact 28dp avatar other dense list rows in this app already use. */
private val MENTION_AVATAR_SIZE = 28.dp

/** DESIGN.md §3 composer "INVIA CON" row: one chip per account genuinely available for sending in
 * THIS room right now — the room's own account (always shown, always the default) plus, only on
 * an SMS/RCS room with an Italian SIM active, the native-SMS bypass alternative (see
 * [ConversationScreen]'s own doc on [ComposerChannel.NativeSms] for why this is the one real
 * choice an already-open room can offer, unlike "Nuovo messaggio"'s full channel picker). */
@Composable
internal fun SendWithRow(
    roomLabel: String,
    roomBadge: MessagingApp?,
    nativeSms: ComposerChannel.NativeSms?,
    selectedId: String?,
    onSelect: (String) -> Unit,
) {
    val c = BrainTheme.colors
    if (nativeSms == null) {
        // No real choice (the common case): a quiet one-line caption saying which account sends, not a row of
        // chips with a lone chip in it — it takes a third of the height and nothing to tap.
        Row(
            Modifier.fillMaxWidth().padding(horizontal = 20.dp, vertical = 2.dp).semantics(mergeDescendants = true) {},
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            if (roomBadge != null) SendWithBadge(roomBadge, size = 14.dp)
            Text(stringResource(Res.string.composer_send_with_label), color = c.t3, style = BrainType.meta)
            Text(roomLabel, color = c.t2, style = BrainType.meta.copy(fontWeight = FontWeight.SemiBold), maxLines = 1, overflow = TextOverflow.Ellipsis)
        }
        return
    }
    Row(
        Modifier.fillMaxWidth().padding(horizontal = 16.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(4.dp),
    ) {
        Text(stringResource(Res.string.composer_send_with_label), color = c.t3, style = BrainType.meta, modifier = Modifier.padding(end = 4.dp))
        MessaggiChip(
            label = roomLabel, selected = selectedId == null || selectedId == ROOM_CHANNEL_ID, compact = true,
            onClick = { onSelect(ROOM_CHANNEL_ID) }, leading = roomBadge?.let { badge -> { SendWithBadge(badge, size = 16.dp) } },
        )
        MessaggiChip(label = nativeSms.label, selected = selectedId == nativeSms.id, compact = true, onClick = { onSelect(nativeSms.id) })
    }
}

@Composable
private fun SendWithBadge(app: MessagingApp, size: androidx.compose.ui.unit.Dp) {
    Box(Modifier.size(size).clip(CircleShape).background(app.color), contentAlignment = Alignment.Center) {
        Icon(app.icon, contentDescription = null, tint = Color.White, modifier = Modifier.size(size * 0.6f))
    }
}

/** Stable id for "this room's own channel" selection — never persisted across rooms (see
 * [io.github.enricof64.eri.messaggi.data.ComposerPrefs.channelIdFor]'s doc: it is keyed by
 * roomId, this constant is only ever compared within one already-selected room). */
internal const val ROOM_CHANNEL_ID = "this-room"
