// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.messaggi.ui

import androidx.compose.animation.core.snap
import androidx.compose.animation.core.tween
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.Orientation
import androidx.compose.foundation.gestures.draggable
import androidx.compose.foundation.gestures.rememberDraggableState
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.IntrinsicSize
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.Reply
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.hapticfeedback.HapticFeedbackType
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalHapticFeedback
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.messaggi.R
import io.github.enricof64.eri.messaggi.domain.ChatMessage
import io.github.enricof64.eri.messaggi.domain.ReplyQuote
import io.github.enricof64.eri.messaggi.domain.swipeReplyOffset
import io.github.enricof64.eri.messaggi.domain.swipeReplyTriggered
import io.github.enricof64.eri.ui.components.reducedMotion
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Radii
import kotlin.math.roundToInt
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.messaggi.resources.*

/** WhatsApp's gesture: drag a message to the right (64 dp, with resistance, one haptic tick when
 * the threshold is crossed), release to reply; the bubble then returns (snaps under reduced
 * motion). Right-only; vertical scrolling is untouched. [enabled] false renders [content] as is. */
@Composable
internal fun SwipeToReplyBox(enabled: Boolean, onReply: () -> Unit, modifier: Modifier = Modifier, content: @Composable () -> Unit) {
    if (!enabled) {
        Box(modifier) { content() }
        return
    }
    val c = BrainTheme.colors
    val haptic = LocalHapticFeedback.current
    val thresholdPx = with(LocalDensity.current) { 64.dp.toPx() }
    val reduced = reducedMotion()
    var raw by remember { mutableFloatStateOf(0f) }
    var dragging by remember { mutableStateOf(false) }
    val shown by animateFloatAsState(
        targetValue = swipeReplyOffset(raw, thresholdPx),
        animationSpec = if (dragging || reduced) snap() else tween(160),
        label = "swipeReply",
    )
    val state = rememberDraggableState { delta ->
        val before = raw
        raw = (raw + delta).coerceAtLeast(0f)
        if (!swipeReplyTriggered(before, thresholdPx) && swipeReplyTriggered(raw, thresholdPx)) {
            haptic.performHapticFeedback(HapticFeedbackType.TextHandleMove)
        }
    }
    Box(
        modifier.draggable(
            state = state, orientation = Orientation.Horizontal,
            onDragStarted = { dragging = true },
            onDragStopped = {
                dragging = false
                val go = swipeReplyTriggered(raw, thresholdPx)
                raw = 0f
                if (go) onReply()
            },
        ),
    ) {
        val progress = (shown / (thresholdPx * 0.8f)).coerceIn(0f, 1f)
        Box(
            Modifier.align(Alignment.CenterStart).padding(start = 12.dp).size(32.dp).alpha(progress)
                .clip(RoundedCornerShape(Radii.field)).background(c.s2),
            contentAlignment = Alignment.Center,
        ) {
            Icon(Icons.AutoMirrored.Rounded.Reply, contentDescription = null, tint = c.t2, modifier = Modifier.size(18.dp))
        }
        Box(Modifier.offset { IntOffset(shown.roundToInt(), 0) }) { content() }
    }
}

@Composable
internal fun replyQuoteSenderLabel(msg: ChatMessage): String =
    if (msg.mine) stringResource(Res.string.reply_quote_you) else msg.senderName

/** The quote shown INSIDE a bubble (and, via [ReplyComposerChip], above the composer): accent bar,
 * sender, two lines of the original. Tapping a found quote calls [onClick] (scroll + highlight). */
@Composable
internal fun ReplyQuoteBlock(quote: ReplyQuote, fg: Color, onClick: () -> Unit, modifier: Modifier = Modifier) {
    val shape = RoundedCornerShape(Radii.thumb)
    val base = modifier.padding(bottom = 6.dp).clip(shape).background(fg.copy(alpha = 0.10f))
    when (quote) {
        is ReplyQuote.Found -> Row(base.clickable(role = Role.Button, onClick = onClick).heightIn(min = 48.dp).height(IntrinsicSize.Min)) {
            Box(Modifier.width(3.dp).fillMaxHeight().background(fg.copy(alpha = 0.6f)))
            Column(Modifier.padding(horizontal = 8.dp, vertical = 4.dp)) {
                Text(replyQuoteSenderLabel(quote.message), color = fg, style = BrainType.meta, fontWeight = FontWeight.SemiBold, maxLines = 1, overflow = TextOverflow.Ellipsis)
                Text(displayBody(quote.message), color = fg.copy(alpha = 0.8f), style = BrainType.meta, maxLines = 2, overflow = TextOverflow.Ellipsis)
            }
        }
        is ReplyQuote.Unavailable -> Row(base.height(IntrinsicSize.Min)) {
            Box(Modifier.width(3.dp).fillMaxHeight().background(fg.copy(alpha = 0.3f)))
            Text(
                stringResource(Res.string.reply_original_unavailable), color = fg.copy(alpha = 0.6f), style = BrainType.meta,
                modifier = Modifier.padding(horizontal = 8.dp, vertical = 4.dp),
            )
        }
    }
}

/** The chip above the composer while a reply is pending: sender, 2 lines, X (48 dp target). */
@Composable
internal fun ReplyComposerChip(quote: ReplyQuote, onCancel: () -> Unit, modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    Row(
        modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 2.dp).clip(RoundedCornerShape(Radii.iconTile)).background(c.s1),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Box(Modifier.padding(start = 0.dp).width(3.dp).heightIn(min = 40.dp).background(c.t2))
        Column(Modifier.weight(1f).padding(horizontal = 10.dp, vertical = 6.dp)) {
            when (quote) {
                is ReplyQuote.Found -> {
                    Text(replyQuoteSenderLabel(quote.message), color = c.t1, style = BrainType.meta, fontWeight = FontWeight.SemiBold, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    Text(displayBody(quote.message), color = c.t3, style = BrainType.meta, maxLines = 2, overflow = TextOverflow.Ellipsis)
                }
                is ReplyQuote.Unavailable -> Text(stringResource(Res.string.reply_original_unavailable), color = c.t3, style = BrainType.meta)
            }
        }
        IconButton(onClick = onCancel) {
            Icon(Icons.Rounded.Close, contentDescription = stringResource(Res.string.reply_cancel), tint = c.t3)
        }
    }
}
