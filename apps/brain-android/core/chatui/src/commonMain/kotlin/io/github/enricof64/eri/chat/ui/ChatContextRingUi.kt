// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.ui

import io.github.enricof64.eri.ui.theme.BrainFontSize
import androidx.compose.animation.animateColorAsState
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Compress
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.Stroke
import org.jetbrains.compose.resources.pluralStringResource
import androidx.compose.ui.semantics.ProgressBarRangeInfo
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.progressBarRangeInfo
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.chat.conversation.ChatContextRing
import io.github.enricof64.eri.chat.conversation.CondenseError
import io.github.enricof64.eri.shared.history.ChatContext
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.components.ContextLevel
import io.github.enricof64.eri.ui.theme.BrainPalette
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import org.jetbrains.compose.resources.StringResource
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.chatui.resources.*
import org.jetbrains.compose.resources.pluralStringResource

/** The ring's colour (data, not UI): aqua, amber from the middle band, rose from the server's threshold. */
fun BrainPalette.contextColor(level: ContextLevel): Color = when (level) {
    ContextLevel.LOW -> aqua
    ContextLevel.MID -> amber
    ContextLevel.HIGH -> rose
}

/**
 * How full this chat's context is (SPEC §34.4) as the composer's 22 dp ring
 * (redesign v1): track s3, arc aqua → amber → rose (red from the server's
 * threshold). A tap opens the context popup ([ChatContextCard]).
 */
@Composable
fun ChatContextRingButton(context: ChatContext, onClick: () -> Unit, modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    val pct = context.pct
    val target = c.contextColor(ChatContextRing.level(context))
    val color by animateColorAsState(target, tween(400), label = "ctx-colour")
    val sweep by animateFloatAsState(360f * ChatContextRing.fraction(pct), tween(400), label = "ctx-sweep")
    val description = stringResource(Res.string.chat_ctx_description, ChatContextRing.percentText(pct))
    Box(
        modifier.size(30.dp).clip(CircleShape).clickable(role = Role.Button, onClick = onClick)
            .semantics { contentDescription = description },
        contentAlignment = Alignment.Center,
    ) {
        Canvas(Modifier.size(22.dp)) {
            val w = 2.5.dp.toPx()
            val d = size.minDimension - w
            val tl = Offset(w / 2, w / 2)
            drawArc(c.s3, 0f, 360f, false, tl, Size(d, d), style = Stroke(w))
            if (sweep > 0.5f) drawArc(color, -90f, sweep, false, tl, Size(d, d), style = Stroke(w, cap = StrokeCap.Round))
        }
    }
}

/**
 * The context part of the chat popup (redesign v1): title + percent, a 6 dp
 * bar with a mark where the server condenses, tokens used of the REAL window
 * (e.g. 121k), the automatic condensation, how many times it happened, and
 * «Condensa ora» ([onCondense] null = not offered now).
 */
@Composable
fun ChatContextCard(context: ChatContext, condensing: Boolean, onCondense: (() -> Unit)?, spend: String? = null) {
    val c = BrainTheme.colors
    val comma = decimalComma()
    val pct = context.pct
    val pctText = ChatContextRing.percentText(pct)
    val used = ChatContextRing.tokens(context.usedTokens, comma)
    val window = ChatContextRing.tokens(context.windowTokens, comma)
    val title = stringResource(Res.string.chat_ctx_title)
    val color = c.contextColor(ChatContextRing.level(context))
    Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(title, style = BrainType.cardTitle.copy(fontSize = BrainFontSize.s15), color = c.t1, modifier = Modifier.weight(1f))
            Text("$pctText %", style = BrainType.mono, color = c.t2)
        }
        val f = ChatContextRing.fraction(pct)
        val mark = (ChatContextRing.highFrom(context.condenseAt) / 100.0).toFloat().coerceIn(0f, 1f)
        BoxWithConstraints(
            Modifier.fillMaxWidth().height(12.dp).semantics {
                contentDescription = title
                progressBarRangeInfo = ProgressBarRangeInfo(f, 0f..1f)
            },
            contentAlignment = Alignment.CenterStart,
        ) {
            Box(Modifier.fillMaxWidth().height(6.dp).clip(CircleShape).background(c.s3)) {
                if (f > 0f) Box(Modifier.fillMaxHeight().fillMaxWidth(f).clip(CircleShape).background(color))
            }
            if (context.auto) Box(Modifier.offset(x = maxWidth * mark).width(1.5.dp).fillMaxHeight().background(c.t3))
        }
        Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
            Text(stringResource(if (context.estimated) Res.string.chat_ctx_usage_estimated else Res.string.chat_ctx_usage, used, window, pctText),
                style = BrainType.bodySmall.copy(fontSize = BrainFontSize.s13, fontWeight = FontWeight.Medium), color = c.t1)
            Text(if (context.auto) stringResource(Res.string.chat_ctx_auto, ChatContextRing.thresholdPercent(context.condenseAt))
                else stringResource(Res.string.chat_ctx_auto_off), style = BrainType.bodySmall.copy(fontSize = BrainFontSize.s13), color = c.t2)
            if (context.condensations > 0) {
                Text(pluralStringResource(Res.plurals.chat_ctx_condensations, context.condensations, context.condensations),
                    style = BrainType.bodySmall.copy(fontSize = BrainFontSize.s13), color = c.t2)
            }
            // SPEC §197: what this chat has cost on API models — as the main model, a second opinion or an advisor
            if (spend != null) Text(spend, style = BrainType.bodySmall.copy(fontSize = BrainFontSize.s13, fontWeight = FontWeight.Medium), color = c.t1)
        }
        if (onCondense != null || condensing) {
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                BrainButton(
                    stringResource(if (condensing) Res.string.chat_ctx_condensing else Res.string.chat_ctx_condense_now),
                    onClick = { onCondense?.invoke() }, enabled = !condensing && onCondense != null, icon = Icons.Rounded.Compress,
                )
                if (condensing) CircularProgressIndicator(Modifier.size(16.dp), strokeWidth = 2.dp, color = c.t2)
            }
        }
    }
}

/** The divider «CONVERSAZIONE CONDENSATA» in the message list (SPEC §34.3): line, Mono 11, line. */
@Composable
fun CondensedDivider(modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    Row(modifier.fillMaxWidth().padding(top = 22.dp), verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(12.dp)) {
        Box(Modifier.weight(1f).height(1.dp).background(c.line2))
        Text(stringResource(Res.string.chat_ctx_divider).uppercase(), style = BrainType.overline, color = c.t3)
        Box(Modifier.weight(1f).height(1.dp).background(c.line2))
    }
}

/** «Condensa ora» refused or failed, in the user's language. */
fun condenseErrorText(e: CondenseError): StringResource = when (e) {
    CondenseError.NOTHING_TO_CONDENSE -> Res.string.chat_ctx_err_nothing
    CondenseError.BUSY -> Res.string.chat_ctx_err_busy
    CondenseError.READ_ONLY -> Res.string.error_read_only
    CondenseError.FAILED -> Res.string.chat_ctx_err_failed
}
