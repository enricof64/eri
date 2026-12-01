// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.approval

import androidx.compose.animation.core.Animatable
import androidx.compose.animation.core.FastOutSlowInEasing
import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.keyframes
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.tween
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.ArrowDownward
import androidx.compose.material.icons.rounded.Check
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.PriorityHigh
import androidx.compose.material.icons.rounded.QuestionMark
import androidx.compose.material.icons.rounded.Remove
import androidx.compose.material.icons.rounded.Schedule
import androidx.compose.material.icons.rounded.Search
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.SideEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.drawWithContent
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.compositeOver
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.ProgressBarRangeInfo
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.progressBarRangeInfo
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chatui.code.rememberAppInFront
import io.github.enricof64.eri.shared.model.AnimationMode
import io.github.enricof64.eri.shared.model.ProgressItem
import io.github.enricof64.eri.shared.model.ProgressList
import io.github.enricof64.eri.shared.model.ProgressLists
import io.github.enricof64.eri.shared.model.ProgressState
import io.github.enricof64.eri.ui.theme.BrainPalette
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType

/** The person's `animations` preference (`playful` | `calm` | `off`; null = playful) for every progress list under it; hosts provide it from the chat prefs. */
val LocalChatAnimations = androidx.compose.runtime.compositionLocalOf<String?> { null }

/**
 * A tool's `progress_list` display (raw JSON of a `tool` step or of an approval outcome) as the card; nothing when it is not a
 * well-formed list. «Technical details» shows the raw display, closed by default.
 */
@Composable
fun ProgressDisplayCard(display: kotlinx.serialization.json.JsonObject, stateKey: String, strings: ProgressStrings, modifier: Modifier = Modifier) {
    val list = remember(display) { ProgressLists.clean(display) } ?: return
    val tech = remember(display) { io.github.enricof64.eri.shared.model.ApprovalSummary.details(display.toString()) }
    ProgressListCard(list, strings, LocalChatAnimations.current, stateKey, modifier, tech)
}

/** What the last render of a card showed, to find the rows whose status just changed (their settled animation plays once). */
private class PrevStatuses { var prev: Map<String, String>? = null }

/**
 * SPEC §312.5b: a live list with the status of each item. A header with the counters, one compact row per item (status icon,
 * label, state), attention rows first with a tinted background, a collapse beyond 8 rows, «Technical details» closed by default.
 * Animations (CSS-equivalent, no library): ACTIVE states (searching, downloading, importing) loop only while the row is on screen,
 * the app is in front and [animations] allows it; SETTLED states animate ONCE when the row enters the state and then stop; a row
 * that is already settled when the card first appears (reload, history) is static; [animations] `off`, or the OS reduce-motion,
 * means no motion at all. Only the summary line is a polite live region.
 */
@Composable
fun ProgressListCard(
    list: ProgressList,
    strings: ProgressStrings,
    /** The person's `animations` preference (`playful` | `calm` | `off`; null/unknown = playful). */
    animations: String?,
    stateKey: String,
    modifier: Modifier = Modifier,
    /** The display's JSON, pretty, for «Technical details»; null = none. */
    technical: String? = null,
) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(14.dp)
    val reduce = rememberReduceMotion()
    val front = rememberAppInFront()
    val mode = AnimationMode.effective(animations, reduce)
    val items = list.items
    var expanded by remember(stateKey) { mutableStateOf(false) }
    var techOpen by remember(stateKey) { mutableStateOf(false) }
    val holder = remember(stateKey) { PrevStatuses() }
    // rows that changed since the last render: their one-shot plays now; nothing on the first render
    val fresh = remember(items) { ProgressLists.changed(holder.prev, items) }
    SideEffect { holder.prev = ProgressLists.snapshot(items) }
    val rows = ProgressLists.visible(items, expanded)
    val footer = ProgressLists.footer(items)
    val footText = (if (footer.finished) strings.footerDone(footer.done, footer.total) else strings.footerRunning(footer.done, footer.total)) +
        (if (footer.finished && footer.review > 0) " · " + strings.review(footer.review) else "")
    Column(modifier.fillMaxWidth().clip(shape).background(c.s1).border(BorderStroke(1.dp, c.line), shape)) {
        Column(Modifier.padding(start = 14.dp, end = 14.dp, top = 12.dp, bottom = 6.dp), verticalArrangement = Arrangement.spacedBy(2.dp)) {
            Text(list.title.ifBlank { strings.label }, style = BrainType.cardTitle, color = c.t1, modifier = Modifier.semantics { heading() })
            if (list.summary.isNotBlank()) Text(list.summary, style = BrainType.meta, color = c.t2)
        }
        Counters(items, strings, Modifier.padding(horizontal = 14.dp).padding(bottom = 10.dp))
        Box(Modifier.fillMaxWidth().height(1.dp).background(c.line))
        rows.forEach { it -> androidx.compose.runtime.key(it.id) { ProgressRow(it, strings, mode, front, it.id in fresh) } }
        if (items.size > ProgressLists.COLLAPSE_AFTER) {
            Box(Modifier.fillMaxWidth().background(c.s2), contentAlignment = Alignment.Center) {
                TextButton(onClick = { expanded = !expanded }) {
                    Text(if (expanded) strings.less else strings.more(items.size - ProgressLists.COLLAPSE_AFTER), color = c.t2, style = BrainType.meta)
                }
            }
        }
        Column(Modifier.fillMaxWidth().padding(horizontal = 14.dp, vertical = 10.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            // the ONLY live region of the card: the summary, which changes with the counters, never per tick
            Text(footText, style = BrainType.meta, color = c.t2, modifier = Modifier.semantics { liveRegion = LiveRegionMode.Polite })
            if (technical != null) {
                Text(strings.tech, style = BrainType.meta, color = c.t2, modifier = Modifier.clickable(role = Role.Button) { techOpen = !techOpen }.padding(vertical = 2.dp))
                if (techOpen) Text(technical, style = BrainType.mono, color = c.t2, modifier = Modifier.horizontalScroll(rememberScrollState()))
            }
        }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun Counters(items: List<ProgressItem>, strings: ProgressStrings, modifier: Modifier) {
    val c = BrainTheme.colors
    FlowRow(modifier, horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
        ProgressLists.counters(items).forEach { (key, n) ->
            val tint = when (key) { "done" -> c.aqua; "progress" -> c.lilac; "not_found", "needs_action" -> c.amber; "failed" -> c.rose; else -> c.t2 }
            val bg = if (key == "queued" || key == "skipped") c.s2 else tint.copy(alpha = 0.15f).compositeOver(c.s1)
            Row(Modifier.clip(CircleShape).background(bg).padding(horizontal = 9.dp, vertical = 3.dp), verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                Box(Modifier.size(7.dp).clip(CircleShape).background(tint))
                Text(strings.counter(key, n), style = BrainType.meta, color = tint)
            }
        }
    }
}

private fun tintOf(status: String, c: BrainPalette): Color = when (status) {
    "searching", "downloading", "importing" -> c.lilac
    "found", "done" -> c.aqua
    "not_found", "needs_action" -> c.amber
    "failed" -> c.rose
    else -> c.t3
}

@Composable
private fun ProgressRow(it: ProgressItem, strings: ProgressStrings, mode: AnimationMode, front: Boolean, fresh: Boolean) {
    val c = BrainTheme.colors
    val tint = tintOf(it.status, c)
    val rowBg = when (it.status) {
        "failed" -> c.rose.copy(alpha = 0.11f).compositeOver(c.s1)
        "needs_action", "not_found" -> c.amber.copy(alpha = 0.12f).compositeOver(c.s1)
        else -> Color.Transparent
    }
    val state = when (val s = ProgressLists.stateOf(it)) { is ProgressState.Percent -> "${s.pct}%"; is ProgressState.Word -> strings.status(s.status) }
    val sub = it.detail.ifBlank { it.sublabel }
    val desc = listOf(it.label, state, sub).filter { s -> s.isNotBlank() }.joinToString(", ")
    Column(Modifier.fillMaxWidth().background(rowBg).padding(horizontal = 14.dp, vertical = 10.dp).semantics(mergeDescendants = true) { contentDescription = desc }) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            val iconBg = if (it.status == "queued" || it.status == "skipped") c.s2 else tint.copy(alpha = 0.15f).compositeOver(c.s1)
            Box(Modifier.size(26.dp).clip(CircleShape).background(iconBg), contentAlignment = Alignment.Center) { StatusIcon(it.status, tint, mode, front, fresh) }
            Column(Modifier.weight(1f)) {
                Text(it.label, style = BrainType.bodySmall, color = c.t1, maxLines = 1, overflow = androidx.compose.ui.text.style.TextOverflow.Ellipsis)
                if (sub.isNotBlank()) Text(sub, style = BrainType.meta, color = c.t2)
            }
            Text(state, style = BrainType.meta, color = if (tint == c.t3) c.t2 else tint)
        }
        val pr = it.progress
        if (it.status == "downloading" && pr != null) {
            ProgressBar(pr.toFloat(), tint, shimmer = mode == AnimationMode.PLAYFUL && front, modifier = Modifier.padding(top = 6.dp, start = 38.dp))
        }
    }
}

@Composable
private fun ProgressBar(value: Float, tint: Color, shimmer: Boolean, modifier: Modifier) {
    val c = BrainTheme.colors
    Box(modifier.fillMaxWidth().height(4.dp).clip(RoundedCornerShape(4.dp)).background(c.s3)
        .semantics { progressBarRangeInfo = ProgressBarRangeInfo(value, 0f..1f) }) {
        Box(Modifier.fillMaxWidth(value.coerceIn(0f, 1f)).height(4.dp).clip(RoundedCornerShape(4.dp)).background(tint).then(if (shimmer) Modifier.shimmer() else Modifier))
    }
}

/** A light band travelling across the filled part of the bar, only while this composable is on screen. */
@Composable
private fun Modifier.shimmer(): Modifier {
    val t = rememberInfiniteTransition(label = "shimmer")
    val x by t.animateFloat(-1f, 1f, infiniteRepeatable(tween(1400, easing = LinearEasing), RepeatMode.Restart), label = "x")
    return drawWithContent {
        drawContent()
        val w = size.width
        drawRect(Brush.horizontalGradient(listOf(Color.Transparent, Color.White.copy(alpha = 0.45f), Color.Transparent),
            startX = x * w, endX = x * w + w), size = size)
    }
}

private fun iconOf(status: String): ImageVector? = when (status) {
    "queued" -> Icons.Rounded.Schedule
    "searching" -> Icons.Rounded.Search
    "found", "done" -> Icons.Rounded.Check
    "not_found" -> Icons.Rounded.QuestionMark
    "downloading" -> Icons.Rounded.ArrowDownward
    "failed" -> Icons.Rounded.Close
    "skipped" -> Icons.Rounded.Remove
    "needs_action" -> Icons.Rounded.PriorityHigh
    else -> null // importing: three bars
}

/** The status icon with its animation: loops only on an ACTIVE row; a settled state plays once when [fresh]; `queued` is static. */
@Composable
private fun StatusIcon(status: String, tint: Color, mode: AnimationMode, front: Boolean, fresh: Boolean) {
    val active = status in ProgressLists.ACTIVE
    val looping = active && mode != AnimationMode.OFF && front
    when {
        looping && status == "importing" -> ImportingBars(tint, calm = mode == AnimationMode.CALM, animate = true)
        status == "importing" -> ImportingBars(tint, calm = true, animate = false)
        looping -> LoopingIcon(status, tint, mode)
        else -> OneShotIcon(status, tint, mode, fresh)
    }
}

@Composable
private fun LoopingIcon(status: String, tint: Color, mode: AnimationMode) {
    val t = rememberInfiniteTransition(label = "loop")
    val icon = iconOf(status) ?: return
    if (mode == AnimationMode.CALM) {
        // calm: only a slow pulse (the web's slow dots)
        val a by t.animateFloat(0.25f, 1f, infiniteRepeatable(tween(2400, easing = FastOutSlowInEasing), RepeatMode.Reverse), label = "a")
        Icon(icon, null, Modifier.size(16.dp).graphicsLayer { alpha = a }, tint = tint)
    } else if (status == "searching") {
        // the lens drifts in a small orbit
        val p by t.animateFloat(0f, 1f, infiniteRepeatable(tween(1400, easing = LinearEasing), RepeatMode.Restart), label = "p")
        val dx = when { p < .25f -> 3f * p / .25f; p < .75f -> 3f - 6f * (p - .25f) / .5f; else -> -3f + 3f * (p - .75f) / .25f }
        val dy = when { p < .25f -> -2f * p / .25f; p < .5f -> -2f - 2f * (p - .25f) / .25f; p < .75f -> -4f + 2f * (p - .5f) / .25f; else -> -2f + 2f * (p - .75f) / .25f }
        Icon(icon, null, Modifier.size(16.dp).graphicsLayer { translationX = dx.dp.toPx(); translationY = dy.dp.toPx() }, tint = tint)
    } else {
        // downloading: a small bounce
        val b by t.animateFloat(0f, -2f, infiniteRepeatable(tween(450, easing = FastOutSlowInEasing), RepeatMode.Reverse), label = "b")
        Icon(icon, null, Modifier.size(16.dp).graphicsLayer { translationY = b.dp.toPx() }, tint = tint)
    }
}

@Composable
private fun ImportingBars(tint: Color, calm: Boolean, animate: Boolean) {
    val t = rememberInfiniteTransition(label = "bars")
    val period = if (calm) 2400 else 1200
    val alphas = (0..2).map { i ->
        if (!animate) 1f else t.animateFloat(0.25f, 1f, infiniteRepeatable(keyframes {
            durationMillis = period
            0.25f at 0; 1f at period * 2 / 5; 0.25f at period * 4 / 5; 0.25f at period
        }, RepeatMode.Restart, androidx.compose.animation.core.StartOffset(if (calm) 0 else i * 200)), label = "a$i").value
    }
    Canvas(Modifier.size(16.dp)) {
        val bw = size.width * 0.19f
        val gap = size.width * 0.075f
        val x0 = (size.width - 3 * bw - 2 * gap) / 2
        for (i in 0..2) drawRoundRect(tint.copy(alpha = alphas[i]), Offset(x0 + i * (bw + gap), size.height * 0.2f), Size(bw, size.height * 0.6f), CornerRadius(bw / 3))
    }
}

/** A settled state: static, or ONE short animation when the row just entered it (never on a first render, never in `off`). */
@Composable
private fun OneShotIcon(status: String, tint: Color, mode: AnimationMode, fresh: Boolean) {
    val icon = iconOf(status) ?: return
    val play = fresh && mode != AnimationMode.OFF && (mode == AnimationMode.PLAYFUL || status == "found" || status == "done")
    val k = remember { Animatable(0f) }
    LaunchedEffect(play, status) {
        if (!play) { k.snapTo(0f); return@LaunchedEffect }
        k.snapTo(0f)
        when (status) {
            "found", "done" -> k.animateTo(1f, tween(if (mode == AnimationMode.CALM) 350 else 600, easing = FastOutSlowInEasing))
            "not_found" -> k.animateTo(1f, tween(900, easing = FastOutSlowInEasing))
            "failed" -> k.animateTo(1f, tween(500, easing = LinearEasing))
            "needs_action" -> k.animateTo(3f, tween(1800, easing = LinearEasing))
            else -> Unit
        }
    }
    val v = k.value
    val m = if (play && v in 0.001f..2.999f) Modifier.graphicsLayer {
        when (status) {
            "found", "done" -> { val s = if (v < .6f) .4f + 0.78f * (v / .6f) else 1.18f - 0.18f * ((v - .6f) / .4f); scaleX = s; scaleY = s; alpha = if (v < .6f) v / .6f else 1f }
            "not_found" -> { rotationZ = if (v < .35f) -14f * v / .35f else if (v < .65f) -14f + 25f * (v - .35f) / .3f else 11f * (1f - (v - .65f) / .35f); translationY = -5.dp.toPx() * (1f - v) }
            "failed" -> { translationX = (when { v < .2f -> -3f * v / .2f; v < .4f -> -3f + 6f * (v - .2f) / .2f; v < .6f -> 3f - 5f * (v - .4f) / .2f; v < .8f -> -2f + 4f * (v - .6f) / .2f; else -> 2f - 2f * (v - .8f) / .2f }).dp.toPx() }
            "needs_action" -> { val ph = v - v.toInt(); translationY = (if (ph < .5f) -2f * ph / .5f else -2f * (1f - ph) / .5f).dp.toPx() }
        }
    } else Modifier
    Icon(icon, null, Modifier.size(16.dp).then(m), tint = tint)
}
