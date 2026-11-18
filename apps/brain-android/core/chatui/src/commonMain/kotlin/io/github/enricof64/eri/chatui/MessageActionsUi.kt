package io.github.enricof64.eri.chatui

import androidx.compose.animation.core.Spring
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.snap
import androidx.compose.animation.core.spring
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.gestures.awaitHorizontalTouchSlopOrCancellation
import androidx.compose.foundation.gestures.horizontalDrag
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.IntrinsicSize
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.Reply
import androidx.compose.material.icons.rounded.Check
import androidx.compose.material.icons.rounded.ChevronLeft
import androidx.compose.material.icons.rounded.ChevronRight
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.ContentCopy
import androidx.compose.material.icons.rounded.Edit
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.hapticfeedback.HapticFeedbackType
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.input.pointer.positionChange
import androidx.compose.ui.platform.LocalClipboardManager
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalHapticFeedback
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chat.conversation.ReplyQuote
import io.github.enricof64.eri.chat.conversation.UiMessage
import io.github.enricof64.eri.chatui.approval.LocalChatAnimations
import io.github.enricof64.eri.chatui.approval.rememberReduceMotion
import io.github.enricof64.eri.chatui.resources.*
import io.github.enricof64.eri.shared.history.MessageSiblings
import io.github.enricof64.eri.shared.history.ReplyRef
import io.github.enricof64.eri.shared.model.AnimationMode
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.coroutines.delay
import org.jetbrains.compose.resources.stringResource
import kotlin.math.roundToInt

// The pieces of «edit, reply, branches» under the messages of ERI Chat on iOS (SPEC §381). Ports of Android's
// MessageItem / ReplyUi, written against common Compose (no `R`, no `Settings`, no `Locale`): Android keeps its own.

/** Everything the message rows need to draw and call the actions; built once per screen from the controller. */
class MessageActionsUi(
    val controller: ChatController,
    /** The message flashing after a tap on a quote that led to it. */
    val highlightId: String?,
    val onOpenQuote: (String) -> Unit,
)

/** A 32 dp icon button of the row under a message. */
@Composable
internal fun MessageActionButton(icon: androidx.compose.ui.graphics.vector.ImageVector, description: String, onClick: () -> Unit) {
    IconButton(onClick = onClick, Modifier.size(32.dp)) {
        Icon(icon, description, Modifier.size(17.dp), tint = BrainTheme.colors.t3)
    }
}

/** «‹ 2/3 ›»: the alternatives of a regenerated answer or an edited question. */
@Composable
fun BranchSwitcher(s: MessageSiblings, onSwitch: (String) -> Unit) {
    val c = BrainTheme.colors
    Row(verticalAlignment = Alignment.CenterVertically) {
        IconButton(onClick = { s.previous?.let(onSwitch) }, enabled = s.previous != null, modifier = Modifier.size(32.dp)) {
            Icon(Icons.Rounded.ChevronLeft, stringResource(Res.string.chat_branch_previous), Modifier.size(18.dp), tint = if (s.previous != null) c.t2 else c.t3.copy(alpha = 0.4f))
        }
        Text(s.label, style = BrainType.mono, color = c.t3)
        IconButton(onClick = { s.next?.let(onSwitch) }, enabled = s.next != null, modifier = Modifier.size(32.dp)) {
            Icon(Icons.Rounded.ChevronRight, stringResource(Res.string.chat_branch_next), Modifier.size(18.dp), tint = if (s.next != null) c.t2 else c.t3.copy(alpha = 0.4f))
        }
    }
}

/** The quoted block at the top of a bubble (SPEC §350.3): writer, two lines of the excerpt, an accent bar. A tap goes to the original. */
@Composable
fun ReplyQuoteBlock(q: ReplyRef, onOpen: ((String) -> Unit)?, modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    val who = ReplyQuote.who(q, stringResource(Res.string.chat_reply_you), stringResource(Res.string.chat_reply_assistant))
    val id = q.id
    val open = onOpen?.takeIf { ReplyQuote.tappable(q) && id != null }
    val openLabel = stringResource(Res.string.chat_reply_quote_open)
    Row(
        modifier.fillMaxWidth().height(IntrinsicSize.Min).clip(RoundedCornerShape(8.dp)).background(c.s3.copy(alpha = 0.55f))
            .then(if (open != null) Modifier.clickable(role = Role.Button) { open(id!!) } else Modifier)
            .semantics(mergeDescendants = true) { contentDescription = listOf(who, q.excerpt).joinToString(": ") + (if (open != null) ". $openLabel" else "") },
    ) {
        Box(Modifier.width(3.dp).fillMaxHeight().background(c.t3))
        Column(Modifier.padding(horizontal = 9.dp, vertical = 6.dp), verticalArrangement = Arrangement.spacedBy(1.dp)) {
            Text(who, style = BrainType.label, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
            Text(q.excerpt, style = BrainType.bodySmall, color = c.t2, maxLines = 2, overflow = TextOverflow.Ellipsis)
        }
    }
}

/** The chip above the composer's field (SPEC §350.3): who, two lines of the quote, a close button; in a WhatsApp chat, the note that it stays here. */
@Composable
fun ReplyChip(q: ReplyRef, whatsapp: Boolean, onCancel: () -> Unit, modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    val who = ReplyQuote.who(q, stringResource(Res.string.chat_reply_you), stringResource(Res.string.chat_reply_assistant))
    val title = stringResource(Res.string.chat_reply_to_name, who)
    Row(
        modifier.fillMaxWidth().clip(RoundedCornerShape(12.dp)).background(c.s2).height(IntrinsicSize.Min)
            .semantics(mergeDescendants = false) { contentDescription = title + ": " + q.excerpt },
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Box(Modifier.width(3.dp).fillMaxHeight().background(c.t3))
        Column(Modifier.weight(1f).padding(start = 10.dp, top = 6.dp, bottom = 6.dp), verticalArrangement = Arrangement.spacedBy(1.dp)) {
            Text(title, style = BrainType.label, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
            Text(q.excerpt, style = BrainType.bodySmall, color = c.t2, maxLines = 2, overflow = TextOverflow.Ellipsis)
            if (whatsapp) Text(stringResource(Res.string.chat_reply_whatsapp_note), style = BrainType.meta, color = c.t3)
        }
        IconButton(onClick = onCancel, Modifier.size(36.dp)) {
            Icon(Icons.Rounded.Close, stringResource(Res.string.chat_reply_cancel), Modifier.size(16.dp), tint = c.t2)
        }
    }
}

/** «Editing: sending creates a new branch», with a close button; the edited question's text is in the field. */
@Composable
fun EditBanner(onCancel: () -> Unit, modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    Row(modifier.fillMaxWidth().padding(start = 10.dp), verticalAlignment = Alignment.CenterVertically) {
        Icon(Icons.Rounded.Edit, null, Modifier.size(14.dp), tint = c.t2)
        Spacer(Modifier.size(Space.sm))
        Text(stringResource(Res.string.chat_editing_banner), style = BrainType.label, color = c.t2, modifier = Modifier.weight(1f))
        IconButton(onClick = onCancel, Modifier.size(32.dp)) {
            Icon(Icons.Rounded.Close, stringResource(Res.string.chat_edit_cancel), Modifier.size(16.dp), tint = c.t2)
        }
    }
}

/** A line above the composer for something that failed or could not be done (dismissable): never a raw exception. */
@Composable
fun NoticeLine(text: String, onDismiss: () -> Unit, modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    Row(modifier.fillMaxWidth().padding(horizontal = Space.gutter, vertical = Space.xs), verticalAlignment = Alignment.Top) {
        Text(text, style = BrainType.meta, color = c.rose, modifier = Modifier.weight(1f).padding(top = 8.dp))
        IconButton(onClick = onDismiss, Modifier.size(32.dp)) {
            Icon(Icons.Rounded.Close, stringResource(Res.string.chat_notice_dismiss), Modifier.size(16.dp), tint = c.t2)
        }
    }
}

/** The distance that arms the reply (SPEC §350.3). */
private val ARM = 64.dp

/** How far the bubble shows [raw] px of finger travel: it follows with resistance (about half), and gives less past the threshold. */
internal fun replyFollow(raw: Float, arm: Float): Float {
    val r = raw.coerceAtLeast(0f)
    return if (r <= arm) r * 0.55f else arm * 0.55f + ((r - arm) * 0.15f).coerceAtMost(arm * 0.3f)
}

/**
 * Swipe a message to the right past ~64 dp to reply (SPEC §350.3): the bubble follows the finger with resistance, a reply
 * icon appears, a haptic tick at the threshold, it springs back on release. Reduced motion (the OS, or the app's `animations`
 * = off): the bubble does not move (the tick and the action stay). A leftward move and a child that scrolls sideways (a
 * wide table) are left alone; [enabled] false = just [content].
 */
@Composable
fun ReplySwipe(enabled: Boolean, onReply: () -> Unit, modifier: Modifier = Modifier, content: @Composable () -> Unit) {
    if (!enabled) { Box(modifier) { content() }; return }
    val density = LocalDensity.current
    val arm = with(density) { ARM.toPx() }
    val haptic = LocalHapticFeedback.current
    val c = BrainTheme.colors
    val reduceMotion = AnimationMode.effective(LocalChatAnimations.current, rememberReduceMotion()) == AnimationMode.OFF
    var raw by remember { mutableFloatStateOf(0f) }
    var dragging by remember { mutableStateOf(false) }
    val reply by rememberUpdatedState(onReply)
    val target = if (dragging) raw else 0f
    val spring = animateFloatAsState(target, if (reduceMotion) snap() else spring(Spring.DampingRatioMediumBouncy, Spring.StiffnessMedium), label = "reply-swipe")
    val shown = if (reduceMotion) (if (dragging) raw else 0f) else spring.value
    val follow = if (reduceMotion) 0f else replyFollow(shown, arm)
    Box(
        modifier.pointerInput(arm) {
            awaitEachGesture {
                val down = awaitFirstDown(requireUnconsumed = true)
                val slop = awaitHorizontalTouchSlopOrCancellation(down.id) { change, over -> if (over > 0f) change.consume() } ?: return@awaitEachGesture
                dragging = true
                raw = 0f
                var armed = false
                val ok = horizontalDrag(slop.id) { change ->
                    raw = (raw + change.positionChange().x).coerceAtLeast(0f)
                    change.consume()
                    val now = raw >= arm
                    if (now && !armed) haptic.performHapticFeedback(HapticFeedbackType.TextHandleMove)
                    armed = now
                }
                val fire = ok && armed
                dragging = false
                if (fire) reply()
            }
        },
    ) {
        val p = (shown / arm).coerceIn(0f, 1f)
        Icon(Icons.AutoMirrored.Rounded.Reply, null, tint = c.t2,
            modifier = Modifier.align(Alignment.CenterStart).padding(start = 6.dp).size(22.dp).alpha(if (shown > 8f) p else 0f))
        Box(Modifier.offset { IntOffset(follow.roundToInt(), 0) }) { content() }
    }
}

/** The row under a message of the person: switcher (when it has alternatives), copy, reply, edit. Stored messages only. */
@Composable
fun UserMessageActions(m: UiMessage, ui: MessageActionsUi, s: io.github.enricof64.eri.chat.conversation.ConversationState) {
    if (m.local) return
    val clipboard = LocalClipboardManager.current
    var copied by remember(m.id) { mutableStateOf(false) }
    LaunchedEffect(copied) { if (copied) { delay(1500); copied = false } }
    val c = ui.controller
    Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.offset(x = 6.dp)) {
        m.siblings?.takeIf { io.github.enricof64.eri.chat.conversation.MessageRules.showsSwitcher(s, m) }?.let { BranchSwitcher(it, c::switchBranch) }
        MessageActionButton(if (copied) Icons.Rounded.Check else Icons.Rounded.ContentCopy, stringResource(Res.string.chat_copy_message)) {
            clipboard.setText(AnnotatedString(m.text)); copied = true
        }
        if (ReplyQuote.canReply(s, m, editing = c.drafts.editing.value != null)) {
            MessageActionButton(Icons.AutoMirrored.Rounded.Reply, stringResource(Res.string.chat_reply)) { c.startReply(m) }
        }
        if (io.github.enricof64.eri.chat.conversation.MessageRules.canEdit(s, m)) {
            MessageActionButton(Icons.Rounded.Edit, stringResource(Res.string.chat_edit)) { c.startEdit(m) }
        }
    }
}

/** The extras of an answer's action row: the switcher and Reply (Copy, Regenerate, Share stay in the shared row). */
@Composable
fun AssistantExtraActions(m: UiMessage, ui: MessageActionsUi, s: io.github.enricof64.eri.chat.conversation.ConversationState) {
    val c = ui.controller
    val switcher = m.siblings?.takeIf { io.github.enricof64.eri.chat.conversation.MessageRules.showsSwitcher(s, m) }
    val canReply = ReplyQuote.canReply(s, m, editing = c.drafts.editing.value != null)
    if (switcher == null && !canReply) return
    Row(verticalAlignment = Alignment.CenterVertically) {
        switcher?.let { BranchSwitcher(it, c::switchBranch) }
        if (canReply) MessageActionButton(Icons.AutoMirrored.Rounded.Reply, stringResource(Res.string.chat_reply)) { c.startReply(m) }
    }
}

/** A message that just came into view by a tap on its quote flashes its background for [HIGHLIGHT_MS]. */
const val HIGHLIGHT_MS = 1500L
