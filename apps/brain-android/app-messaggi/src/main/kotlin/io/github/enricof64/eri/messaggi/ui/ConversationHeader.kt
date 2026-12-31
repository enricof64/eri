// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.messaggi.ui

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.rounded.Search
import androidx.compose.material.icons.rounded.Call
import androidx.compose.material.icons.rounded.Fullscreen
import androidx.compose.material.icons.rounded.FullscreenExit
import androidx.compose.material.icons.rounded.MoreVert
import androidx.compose.material.icons.rounded.PermMedia
import androidx.compose.material.icons.rounded.Videocam
import androidx.compose.material3.Button
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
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
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.messaggi.R
import io.github.enricof64.eri.messaggi.data.AvatarLoader
import io.github.enricof64.eri.ui.components.BrainOutlineIconButton
import io.github.enricof64.eri.ui.components.EriOrb
import io.github.enricof64.eri.ui.components.MessagingApp
import io.github.enricof64.eri.ui.components.OrbStyle
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.messaggi.resources.*

/** DESIGN.md §3 "Header": back, 38dp avatar+badge, name 16sp/600 with the mono subtitle under it,
 * a call button, then the 32dp ERI orb — now a real menu ("Riassumi" / "Chiedi a ERI" / "Bozza di
 * risposta"), same anchored-[DropdownMenu]-on-its-own-button pattern this screen's own "+"
 * attachment menu and [ChatListScreen]'s [MuteDurationMenu] already use, not a new bottom sheet
 * invented for this one spot. */
@Composable
internal fun ChatHeader(
    title: String,
    subtitle: String?,
    avatarMxc: String?,
    contactPhoneCandidate: String?,
    avatars: AvatarLoader?,
    badge: MessagingApp?,
    onBack: () -> Unit,
    onTitleClick: (() -> Unit)?,
    onCallClick: (() -> Unit)?,
    onAssistSummarize: () -> Unit,
    onAssistAskEri: () -> Unit,
    onAssistDraftReply: () -> Unit,
    /** Feature request ("Media, link e documenti" per-chat gallery) — this header had no
     * overflow/menu affordance of its own before this round (unlike [FoldChatHeader]'s
     * [onMenuClick], which this round repurposes instead), so a new dedicated icon button is the
     * minimal addition, not a rewire of [onTitleClick] (that tap is reserved for the native
     * contact card / the "Partecipanti" group screen — see this screen's own doc on [onTitleClick]). */
    onMediaGalleryClick: () -> Unit = {},
    onSearchClick: () -> Unit = {},
    /** "Focus on this chat" (PO bug report, Fold 8 unfolded) at the 600-840dp width, where this
     * header (not [FoldChatHeader]) is what's shown — see [ConversationScreen]'s own doc on why
     * [onToggleFocus] is nullable: `null` (the phone/narrow call site's default) renders no button
     * at all, since that layout has no rail to hide in the first place. */
    isFocusMode: Boolean = false,
    onToggleFocus: (() -> Unit)? = null,
) {
    val c = BrainTheme.colors
    // A dedicated key, not the shared [R.string.eri_summary_cd] ("ERI summary" — also used by
    // [ChatListScreen]'s own single-purpose summary orb and [CategoryPanel]'s): this orb is now a
    // three-action menu, not a summary shortcut, so "ERI summary" alone would mislabel it for
    // accessibility.
    val chatAssistCd = stringResource(Res.string.chat_assist_cd)
    var assistMenuOpen by remember { mutableStateOf(false) }
    Row(
        Modifier.fillMaxWidth().statusBarsPadding().padding(horizontal = 8.dp, vertical = 8.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        IconButton(onClick = onBack) {
            Icon(Icons.AutoMirrored.Rounded.ArrowBack, contentDescription = stringResource(Res.string.back), tint = c.t1)
        }
        if (avatars != null) {
            ChatAvatar(title, avatarMxc, contactPhoneCandidate, avatars, size = 38.dp, app = badge, badgeBorderColor = c.bg)
            Spacer(modifier = Modifier.size(10.dp))
        }
        Column(
            Modifier.weight(1f).clickable(enabled = onTitleClick != null) { onTitleClick?.invoke() },
        ) {
            Text(
                title, style = BrainType.body.copy(fontSize = 16.sp, fontWeight = FontWeight.SemiBold), color = c.t1,
                maxLines = 1, overflow = TextOverflow.Ellipsis,
            )
            if (subtitle != null) {
                Text(
                    subtitle, style = BrainType.caption, color = c.t3,
                    maxLines = 1, overflow = TextOverflow.Ellipsis,
                )
            }
        }
        IconButton(onClick = onSearchClick) {
            Icon(Icons.Rounded.Search, contentDescription = stringResource(Res.string.search_cd), tint = c.t1)
        }
        IconButton(onClick = onMediaGalleryClick) {
            Icon(Icons.Rounded.PermMedia, contentDescription = stringResource(Res.string.media_gallery_cd), tint = c.t1)
        }
        if (onCallClick != null) {
            IconButton(onClick = onCallClick) {
                Icon(Icons.Rounded.Call, contentDescription = stringResource(Res.string.call_cd), tint = c.t1)
            }
        }
        if (onToggleFocus != null) {
            IconButton(onClick = onToggleFocus) {
                Icon(
                    if (isFocusMode) Icons.Rounded.FullscreenExit else Icons.Rounded.Fullscreen,
                    contentDescription = stringResource(if (isFocusMode) Res.string.collapse_chat_cd else Res.string.expand_chat_cd),
                    tint = c.t1,
                )
            }
        }
        Box {
            Box(
                Modifier.size(32.dp).clip(CircleShape).clickable(role = Role.Button, onClick = { assistMenuOpen = true })
                    .semantics { contentDescription = chatAssistCd },
                contentAlignment = Alignment.Center,
            ) { EriOrb(size = 32.dp, style = OrbStyle.TopBar) }
            DropdownMenu(expanded = assistMenuOpen, onDismissRequest = { assistMenuOpen = false }) {
                DropdownMenuItem(
                    text = { Text(stringResource(Res.string.chat_assist_summarize)) },
                    onClick = { assistMenuOpen = false; onAssistSummarize() },
                )
                DropdownMenuItem(
                    text = { Text(stringResource(Res.string.chat_assist_ask)) },
                    onClick = { assistMenuOpen = false; onAssistAskEri() },
                )
                DropdownMenuItem(
                    text = { Text(stringResource(Res.string.chat_assist_draft)) },
                    onClick = { assistMenuOpen = false; onAssistDraftReply() },
                )
            }
        }
    }
}

/** DESIGN.md §4 (restyle stage 5), the Fold chat pane's own header: 72dp, 42dp avatar+badge, name
 * + mono subtitle, then OUTLINED (not filled) buttons for call/video/menu — [BrainOutlineIconButton],
 * the same component the rest of this app family already uses for an outlined circular action
 * (e.g. `PhoneApp`'s own header icons). No back arrow: unlike [ChatHeader], this pane has nothing
 * of its own to go "back" to — the rail is always one tap away (or, in focus mode, this header's
 * own fifth button right below) — and no ERI orb either: DESIGN.md §4's own one-line spec for this
 * header only calls out the avatar/name and the three outlined buttons, and this pane already has
 * its own ERI entry point lower down ([ReplyWithEriCard]), so a second one up here felt like
 * scope beyond what was actually asked, not a removal of anything that existed before (this
 * header is new in this stage, it never had an orb to begin with).
 *
 * Deviation this round (feature request, "Media, link e documenti"): a FOURTH outlined button,
 * one more than DESIGN.md §4's own three-button spec for this pane. [onMenuClick] itself is left
 * untouched (its own doc already calls it a no-op reserved for a future generic overflow menu —
 * repurposing it for this one specific feature would risk colliding with whatever that menu ends
 * up holding), so this adds a dedicated icon instead, matching the plain [ChatHeader]'s own new
 * button one-for-one rather than leaving the Fold pane without the feature at all.
 *
 * Second deviation, same round (PO bug report, Fold 8 unfolded): a FIFTH outlined button, "focus
 * on this chat" ([isFocusMode]/[onToggleFocus] — see [ConversationScreen]'s own doc on them). Not
 * in DESIGN.md §4 either, same "add a dedicated icon rather than overload [onMenuClick]" reasoning
 * as the media-gallery one right above it. One button, two icons: `Fullscreen` (expand) when
 * [isFocusMode] is off, `FullscreenExit` (collapse) when it's on — the single spot the task's own
 * "an obvious way back" requirement asks for, rather than a second button appearing only in focus
 * mode that the owner would have to hunt for. */
@Composable
internal fun FoldChatHeader(
    title: String,
    subtitle: String?,
    avatarMxc: String?,
    contactPhoneCandidate: String?,
    avatars: AvatarLoader?,
    badge: MessagingApp?,
    onTitleClick: (() -> Unit)?,
    onCallClick: (() -> Unit)?,
    onVideoClick: (() -> Unit)?,
    onMenuClick: (() -> Unit)?,
    onMediaGalleryClick: () -> Unit = {},
    isFocusMode: Boolean = false,
    onToggleFocus: () -> Unit = {},
    onSearchClick: () -> Unit = {},
) {
    val c = BrainTheme.colors
    Row(
        Modifier.fillMaxWidth().statusBarsPadding().heightIn(min = 72.dp).padding(horizontal = 16.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        if (avatars != null) {
            ChatAvatar(title, avatarMxc, contactPhoneCandidate, avatars, size = 42.dp, app = badge, badgeBorderColor = c.bg)
        }
        Column(Modifier.weight(1f).clickable(enabled = onTitleClick != null) { onTitleClick?.invoke() }) {
            Text(
                title, style = BrainType.body.copy(fontSize = 16.sp, fontWeight = FontWeight.SemiBold), color = c.t1,
                maxLines = 1, overflow = TextOverflow.Ellipsis,
            )
            if (subtitle != null) {
                Text(
                    subtitle, style = BrainType.caption, color = c.t3,
                    maxLines = 1, overflow = TextOverflow.Ellipsis,
                )
            }
        }
        BrainOutlineIconButton(Icons.Rounded.Search, stringResource(Res.string.search_cd), onSearchClick, size = 36.dp)
        BrainOutlineIconButton(Icons.Rounded.PermMedia, stringResource(Res.string.media_gallery_cd), onMediaGalleryClick, size = 36.dp)
        // Only shown when something is wired: these three used to render as buttons that did nothing.
        if (onCallClick != null) BrainOutlineIconButton(Icons.Rounded.Call, stringResource(Res.string.call_cd), onCallClick, size = 36.dp)
        if (onVideoClick != null) BrainOutlineIconButton(Icons.Rounded.Videocam, stringResource(Res.string.video_cd), onVideoClick, size = 36.dp)
        if (onMenuClick != null) BrainOutlineIconButton(Icons.Rounded.MoreVert, stringResource(Res.string.menu_cd), onMenuClick, size = 36.dp)
        BrainOutlineIconButton(
            if (isFocusMode) Icons.Rounded.FullscreenExit else Icons.Rounded.Fullscreen,
            stringResource(if (isFocusMode) Res.string.collapse_chat_cd else Res.string.expand_chat_cd),
            onToggleFocus, size = 36.dp,
        )
    }
}
