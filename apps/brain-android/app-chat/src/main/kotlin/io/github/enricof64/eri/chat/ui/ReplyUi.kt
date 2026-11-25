package io.github.enricof64.eri.chat.ui

import android.provider.Settings
import androidx.compose.animation.core.Spring
import androidx.compose.animation.core.animateFloatAsState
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
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.Reply
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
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
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalHapticFeedback
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chat.R
import io.github.enricof64.eri.chat.conversation.ReplyQuote
import io.github.enricof64.eri.shared.history.ReplyRef
import io.github.enricof64.eri.shared.model.AnimationMode
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import kotlin.math.roundToInt
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.chatui.resources.*

/** SPEC §350.3: the system's «remove animations» (or the app's own `animations` = off): no follow, no spring, no fade. */
@Composable
fun rememberReplyReduceMotion(animations: String?): Boolean {
    val context = LocalContext.current
    val system = remember {
        runCatching { Settings.Global.getFloat(context.contentResolver, Settings.Global.ANIMATOR_DURATION_SCALE, 1f) == 0f }.getOrDefault(false)
    }
    return AnimationMode.effective(animations, system) == AnimationMode.OFF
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
 * icon appears, a haptic tick at the threshold, it springs back on release. Reduced motion: the bubble does not move
 * (the tick and the action stay). A leftward move is left alone (scroll, the drawer); [enabled] false = just [content].
 */
@Composable
fun ReplySwipe(enabled: Boolean, reduceMotion: Boolean, onReply: () -> Unit, modifier: Modifier = Modifier, content: @Composable () -> Unit) {
    if (!enabled) { Box(modifier) { content() }; return }
    val density = LocalDensity.current
    val arm = with(density) { ARM.toPx() }
    val haptic = LocalHapticFeedback.current
    val c = BrainTheme.colors
    var raw by remember { mutableFloatStateOf(0f) }
    var dragging by remember { mutableStateOf(false) }
    val reply by rememberUpdatedState(onReply)
    val target = if (dragging) raw else 0f
    val spring = animateFloatAsState(target, if (reduceMotion) androidx.compose.animation.core.snap() else spring(Spring.DampingRatioMediumBouncy, Spring.StiffnessMedium), label = "reply-swipe")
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

/** The quoted block at the top of a bubble (SPEC §350.3): writer, 2 lines of the excerpt, an accent bar. A tap goes to the original. */
@Composable
fun ReplyQuoteBlock(q: ReplyRef, assistantName: String, onOpen: ((String) -> Unit)?, modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    val who = ReplyQuote.who(q, stringResource(Res.string.reply_you), assistantName)
    val id = q.id
    val open = onOpen?.takeIf { ReplyQuote.tappable(q) && id != null }
    val openLabel = stringResource(Res.string.reply_quote_open)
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

/** The chip above the composer's field (SPEC §350.3): who, 2 lines of the quote, X; in a WhatsApp chat the note that it stays here. */
@Composable
fun ReplyChip(q: ReplyRef, assistantName: String, whatsapp: Boolean, onCancel: () -> Unit, modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    val who = ReplyQuote.who(q, stringResource(Res.string.reply_you), assistantName)
    val title = stringResource(Res.string.reply_to_name, who)
    val note = stringResource(Res.string.reply_whatsapp_note)
    Row(
        modifier.fillMaxWidth().clip(RoundedCornerShape(12.dp)).background(c.s2).height(IntrinsicSize.Min)
            .semantics(mergeDescendants = false) { contentDescription = title + ": " + q.excerpt },
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Box(Modifier.width(3.dp).fillMaxHeight().background(c.t3))
        Column(Modifier.weight(1f).padding(start = 10.dp, top = 6.dp, bottom = 6.dp), verticalArrangement = Arrangement.spacedBy(1.dp)) {
            Text(title, style = BrainType.label, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
            Text(q.excerpt, style = BrainType.bodySmall, color = c.t2, maxLines = 2, overflow = TextOverflow.Ellipsis)
            if (whatsapp) Text(note, style = BrainType.meta, color = c.t3)
        }
        ChatIconButton(Icons.Rounded.Close, stringResource(Res.string.reply_cancel), onClick = onCancel, size = 36.dp, iconSize = 16.dp, tint = c.t2)
    }
}
