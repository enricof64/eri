// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.messaggi.ui

import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.CloudOff
import androidx.compose.material.icons.rounded.Forum
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.tooling.preview.Preview
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.components.reducedMotion
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.ThemeMode
import io.github.enricof64.eri.messaggi.resources.*
import org.jetbrains.compose.resources.stringResource

/** Loading, error and empty states of the chat list (SPEC §684). */

/** What «Riprova» does: provided once at the top of [MessaggiApp]. */
val LocalRetrySync = androidx.compose.runtime.staticCompositionLocalOf<() -> Unit> { {} }

/** One grey placeholder block; pulses softly unless the system asks for reduced motion. */
@Composable
private fun SkeletonBlock(modifier: Modifier, shape: androidx.compose.ui.graphics.Shape = RoundedCornerShape(7.dp)) {
    val c = BrainTheme.colors
    val alpha = if (reducedMotion()) {
        0.7f
    } else {
        val t = rememberInfiniteTransition(label = "skeleton")
        val a by t.animateFloat(0.45f, 0.9f, infiniteRepeatable(tween(900, easing = LinearEasing), RepeatMode.Reverse), label = "skeletonAlpha")
        a
    }
    Box(modifier.alpha(alpha).clip(shape).background(c.s3))
}

/** Placeholder rows in the shape of the real ones, instead of a spinner while the first sync lands. */
@Composable
internal fun ChatListSkeleton(rows: Int = 7, modifier: Modifier = Modifier.fillMaxSize()) {
    val loadingCd = stringResource(Res.string.loading_chats_cd)
    Column(modifier.semantics { contentDescription = loadingCd }) {
        repeat(rows) { i ->
            Row(
                Modifier.fillMaxWidth().padding(horizontal = 20.dp, vertical = 12.dp).clearAndSetSemantics { },
                verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp),
            ) {
                SkeletonBlock(Modifier.size(48.dp), CircleShape)
                Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(9.dp)) {
                    SkeletonBlock(Modifier.fillMaxWidth(if (i % 2 == 0) 0.45f else 0.35f).height(14.dp))
                    SkeletonBlock(Modifier.fillMaxWidth(if (i % 3 == 0) 0.85f else 0.65f).height(12.dp))
                }
            }
        }
    }
}

/** A sync error as a banner with «Riprova»: says what happened, reassures, offers the action. [detail] is the raw cause. */
@Composable
internal fun SyncErrorBanner(detail: String, onRetry: () -> Unit, modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(18.dp)
    Column(
        modifier.fillMaxWidth().clip(shape).background(c.s1).border(1.dp, c.rose, shape).padding(14.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        Row(horizontalArrangement = Arrangement.spacedBy(10.dp), verticalAlignment = Alignment.Top) {
            Icon(Icons.Rounded.CloudOff, contentDescription = null, tint = c.rose, modifier = Modifier.size(20.dp))
            Column(verticalArrangement = Arrangement.spacedBy(2.dp)) {
                Text(stringResource(Res.string.sync_error_title), color = c.t1, style = BrainType.body.copy(fontWeight = FontWeight.Medium))
                Text(stringResource(Res.string.sync_error_reassure), color = c.t2, style = BrainType.meta)
                if (detail.isNotBlank()) Text(stringResource(Res.string.sync_error, detail), color = c.t3, style = BrainType.meta)
            }
        }
        BrainButton(stringResource(Res.string.retry_action), onRetry)
    }
}

/** Why the chat list is empty: each reason gets its own wording (and, where one exists, its own way out). */
internal enum class EmptyChatsReason { NO_CHATS, UNREAD, SEARCH, ARCHIVE, ACCOUNT }

/** The empty list: a gradient tile with an icon, a title and a hint (the old one was a bare grey line). */
@Composable
internal fun EmptyChatsState(
    unreadOnly: Boolean, modifier: Modifier = Modifier.fillMaxSize(),
    reason: EmptyChatsReason = if (unreadOnly) EmptyChatsReason.UNREAD else EmptyChatsReason.NO_CHATS,
    onAction: (() -> Unit)? = null,
) {
    val c = BrainTheme.colors
    val (title, hint) = when (reason) {
        EmptyChatsReason.NO_CHATS -> Res.string.no_chats to Res.string.empty_chats_hint
        EmptyChatsReason.UNREAD -> Res.string.no_unread_chats to Res.string.empty_unread_hint
        EmptyChatsReason.SEARCH -> Res.string.no_chats_search to Res.string.empty_search_hint
        EmptyChatsReason.ARCHIVE -> Res.string.no_chats_archive to Res.string.empty_archive_hint
        EmptyChatsReason.ACCOUNT -> Res.string.no_chats_account to Res.string.empty_account_hint
    }
    val actionLabel = when (reason) {
        EmptyChatsReason.SEARCH -> Res.string.empty_clear_search
        EmptyChatsReason.ACCOUNT -> Res.string.empty_show_all_accounts
        else -> null
    }
    Box(modifier.padding(32.dp), contentAlignment = Alignment.Center) {
        Column(horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Box(
                Modifier.size(88.dp).clip(RoundedCornerShape(30.dp))
                    .background(Brush.linearGradient(listOf(c.aqua.copy(alpha = 0.35f), c.lilac.copy(alpha = 0.35f)))),
                contentAlignment = Alignment.Center,
            ) { Icon(Icons.Rounded.Forum, contentDescription = null, tint = c.t1, modifier = Modifier.size(36.dp)) }
            Text(
                stringResource(title),
                color = c.t1, style = BrainType.body.copy(fontWeight = FontWeight.Medium), textAlign = TextAlign.Center,
                modifier = Modifier.padding(top = 12.dp),
            )
            Text(stringResource(hint), color = c.t3, style = BrainType.meta, textAlign = TextAlign.Center)
            if (actionLabel != null && onAction != null) BrainButton(stringResource(actionLabel), onAction, modifier = Modifier.padding(top = 8.dp))
        }
    }
}

/** The «sta scrivendo» bubble (only when the bridge forwards `m.typing`): three dots, still under reduced motion. */
@Composable
internal fun TypingBubble(modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    val typingCd = stringResource(Res.string.typing_cd)
    val still = reducedMotion()
    val phase = if (still) 0f else {
        val t = rememberInfiniteTransition(label = "typing")
        val p by t.animateFloat(0f, 3f, infiniteRepeatable(tween(1200, easing = LinearEasing)), label = "typingPhase")
        p
    }
    Row(
        modifier.padding(start = 12.dp, top = 4.dp, bottom = 4.dp).semantics { contentDescription = typingCd }
            .clip(RoundedCornerShape(topStart = 6.dp, topEnd = 20.dp, bottomEnd = 20.dp, bottomStart = 6.dp)).background(c.s1)
            .padding(horizontal = 14.dp, vertical = 12.dp),
        horizontalArrangement = Arrangement.spacedBy(4.dp),
    ) {
        repeat(3) { i ->
            val on = still || phase.toInt() == i
            Box(Modifier.size(7.dp).alpha(if (on) 0.9f else 0.35f).clip(CircleShape).background(c.t3))
        }
    }
}

/** The local bubble of a GIF on its way (SPEC §708): a spinner, «Invio GIF…» and «Annulla», shown at once on the tap. */
@Composable
internal fun GifSendingBubble(roomId: String, onCancel: () -> Unit, modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    val tone = LocalChatColorPreset.current.toneFor(roomId)
    val bg = tone?.bg(c.isDark) ?: c.t1
    val fg = tone?.fg(c.isDark) ?: c.bg
    Row(Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 4.dp), horizontalArrangement = Arrangement.End) {
        Row(
            modifier.clip(RoundedCornerShape(topStart = 20.dp, topEnd = 6.dp, bottomEnd = 6.dp, bottomStart = 20.dp)).background(bg)
                .padding(start = 14.dp, end = 4.dp, top = 2.dp, bottom = 2.dp),
            verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            androidx.compose.material3.CircularProgressIndicator(Modifier.size(16.dp), strokeWidth = 2.dp, color = fg)
            Text(stringResource(Res.string.gif_sending), color = fg, style = BrainType.body)
            androidx.compose.material3.TextButton(onClick = onCancel) { Text(stringResource(Res.string.gif_cancel), color = fg) }
        }
    }
}

@Preview(name = "Stati vuoto/errore/caricamento", showBackground = true, backgroundColor = 0xFF0C0D0F, heightDp = 900)
@Composable
private fun LoadingAndErrorStatesPreview() {
    BrainTheme(ThemeMode.DARK) {
        Column(Modifier.fillMaxSize().background(BrainTheme.colors.bg)) {
            SyncErrorBanner("timeout", {}, Modifier.padding(16.dp))
            ChatListSkeleton(3, Modifier.fillMaxWidth())
            TypingBubble()
            EmptyChatsState(unreadOnly = false, modifier = Modifier.height(260.dp))
        }
    }
}
