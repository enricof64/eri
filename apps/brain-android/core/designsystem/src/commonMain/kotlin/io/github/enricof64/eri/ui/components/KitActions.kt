// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.ui.components

import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.animateColorAsState
import androidx.compose.animation.core.animateDpAsState
import androidx.compose.animation.core.tween
import androidx.compose.animation.expandVertically
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.shrinkVertically
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.IntrinsicSize
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.AccountTree
import androidx.compose.material.icons.rounded.ExpandLess
import androidx.compose.material.icons.rounded.ExpandMore
import androidx.compose.material3.Icon
import androidx.compose.material3.minimumInteractiveComponentSize
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.Immutable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.PathEffect
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.toggleableState
import androidx.compose.ui.state.ToggleableState
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType

// Actions and states shared by the apps (Second Brain, ERI Chat, Notes, Tasks):
// pill buttons, switch, dashed empty state / tile, the «N passaggi» steps pill.

/** The button looks (web `.btn--primary/--secondary/--ghost/--danger`; Outline is the bare `.btn`). */
enum class ButtonKind { Primary, Secondary, Outline, Ghost, Danger }

/**
 * Pill button. [kind] picks the look: Primary = t1 fill + bg text; Secondary = s2 fill; Outline = `line2`
 * border + t1; Ghost = text only; Danger = rose outline and text. When [kind] is null the older [filled]
 * flag decides (true → Primary, false → Outline), so existing call sites are unchanged.
 */
@Composable
fun BrainButton(
    label: String,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    filled: Boolean = true,
    icon: ImageVector? = null,
    height: Dp = 38.dp,
    enabled: Boolean = true,
    kind: ButtonKind? = null,
) {
    val c = BrainTheme.colors
    val k = kind ?: if (filled) ButtonKind.Primary else ButtonKind.Outline
    val fg = when (k) {
        ButtonKind.Primary -> c.bg
        ButtonKind.Ghost -> c.t2
        ButtonKind.Danger -> c.rose
        else -> c.t1
    }
    val look = when (k) {
        ButtonKind.Primary -> Modifier.background(c.t1)
        ButtonKind.Secondary -> Modifier.background(c.s2)
        ButtonKind.Outline -> Modifier.border(1.dp, c.line2, CircleShape)
        ButtonKind.Ghost -> Modifier
        ButtonKind.Danger -> Modifier.border(1.dp, c.rose, CircleShape)
    }
    // drawn [height] high; the touch target is at least 48 dp
    Box(
        modifier.minimumInteractiveComponentSize().clip(CircleShape)
            .clickable(enabled = enabled, role = Role.Button, onClick = onClick),
        contentAlignment = Alignment.Center,
    ) {
        Row(
            Modifier.height(height).clip(CircleShape).then(look)
                .padding(horizontal = if (height >= 40.dp) 18.dp else 14.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(6.dp, Alignment.CenterHorizontally),
        ) {
            if (icon != null) Icon(icon, null, tint = fg.copy(alpha = if (enabled) 1f else 0.5f), modifier = Modifier.size(18.dp))
            Text(
                label, color = fg.copy(alpha = if (enabled) 1f else 0.5f), maxLines = 1,
                style = BrainType.label.copy(fontWeight = if (k == ButtonKind.Primary) FontWeight.SemiBold else FontWeight.Medium),
            )
        }
    }
}

/** Switch: 44×26 track (on = t1, off = s3), 20 dp knob (on = bg, off = t2), 0.2 s. */
@Composable
fun BrainSwitch(checked: Boolean, onCheckedChange: (Boolean) -> Unit, modifier: Modifier = Modifier, enabled: Boolean = true) {
    val c = BrainTheme.colors
    val track by animateColorAsState(if (checked) c.t1 else c.s3, tween(200), label = "track")
    val knob by animateColorAsState(if (checked) c.bg else c.t2, tween(200), label = "knob")
    val x by animateDpAsState(if (checked) 21.dp else 3.dp, tween(200), label = "knobX")
    // the track is drawn 44×26; the touch target is at least 48 dp
    Box(
        modifier.minimumInteractiveComponentSize().clip(CircleShape)
            .clickable(enabled = enabled, role = Role.Switch) { onCheckedChange(!checked) }
            .semantics { toggleableState = ToggleableState(checked) },
        contentAlignment = Alignment.Center,
    ) {
        Box(Modifier.size(44.dp, 26.dp).clip(CircleShape).background(track)) {
            Box(Modifier.offset(x = x, y = 3.dp).size(20.dp).clip(CircleShape).background(knob))
        }
    }
}

/** A 1.5 dp dashed `line2` outline (empty states, «Nuovo agente» tile). */
fun Modifier.dashedOutline(color: Color, radius: Dp, width: Dp = 1.5.dp): Modifier = drawBehind {
    val w = width.toPx()
    drawRoundRect(
        color, topLeft = androidx.compose.ui.geometry.Offset(w / 2, w / 2),
        size = androidx.compose.ui.geometry.Size(size.width - w, size.height - w),
        cornerRadius = CornerRadius(radius.toPx()),
        style = Stroke(width = w, pathEffect = PathEffect.dashPathEffect(floatArrayOf(6.dp.toPx(), 5.dp.toPx()))),
    )
}

/** Dashed empty state: radius 22, padding 40×20, centred content (e.g. orb + example prompt + button). */
@Composable
fun BrainDashedEmpty(modifier: Modifier = Modifier, content: @Composable ColumnScope.() -> Unit) {
    Column(
        modifier.fillMaxWidth().dashedOutline(BrainTheme.colors.line2, 22.dp).padding(horizontal = 20.dp, vertical = 40.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.spacedBy(10.dp),
        content = content,
    )
}

/** Dashed tile (radius 20, min 132): the «add» tile closing a grid. */
@Composable
fun BrainDashedTile(title: String, icon: ImageVector, onClick: () -> Unit, modifier: Modifier = Modifier, subtitle: String? = null) {
    val c = BrainTheme.colors
    Column(
        modifier.fillMaxWidth().heightIn(min = 132.dp).clip(RoundedCornerShape(20.dp)).dashedOutline(c.line2, 20.dp)
            .clickable(role = Role.Button, onClick = onClick).padding(14.dp),
        verticalArrangement = Arrangement.spacedBy(14.dp),
    ) {
        Icon(icon, null, tint = c.t2, modifier = Modifier.size(22.dp))
        Column(verticalArrangement = Arrangement.spacedBy(3.dp)) {
            Text(title, style = BrainType.cardTitle, color = c.t1)
            if (subtitle != null) Text(subtitle, style = BrainType.meta, color = c.t3, maxLines = 2)
        }
    }
}

/** One step of an ERI turn: icon, label, duration; [attention] = the ask-user step (amber). */
@Immutable
data class BrainStep(val icon: ImageVector, val label: String, val duration: String? = null, val attention: Boolean = false)

/**
 * The «N passaggi · 24 s» outline pill above an ERI reply; [expanded] shows the
 * steps as a timeline with a 1 px left border.
 */
@Composable
fun BrainStepsPill(
    label: String,
    steps: List<BrainStep>,
    expanded: Boolean,
    onToggle: () -> Unit,
    modifier: Modifier = Modifier,
) {
    val c = BrainTheme.colors
    Column(modifier, verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Row(
            Modifier.height(32.dp).clip(CircleShape).border(1.dp, c.line2, CircleShape)
                .clickable(role = Role.Button, onClick = onToggle)
                .semantics { stateDescription = if (expanded) "aperto" else "chiuso" }
                .padding(start = 10.dp, end = 12.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            Icon(Icons.Rounded.AccountTree, null, tint = c.t2, modifier = Modifier.size(17.dp))
            Text(label, style = BrainType.label, color = c.t2, maxLines = 1)
            Icon(if (expanded) Icons.Rounded.ExpandLess else Icons.Rounded.ExpandMore, null, tint = c.t3, modifier = Modifier.size(18.dp))
        }
        AnimatedVisibility(expanded, enter = expandVertically() + fadeIn(), exit = shrinkVertically() + fadeOut()) {
            Row(Modifier.padding(start = 16.dp).height(IntrinsicSize.Min)) {
                Box(Modifier.width(1.dp).fillMaxHeight().background(c.line2))
                Column(Modifier.padding(start = 14.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    steps.forEach { s ->
                        val tint = if (s.attention) c.amber else c.t2
                        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                            Icon(s.icon, null, tint = tint, modifier = Modifier.size(16.dp))
                            Text(s.label, style = BrainType.bodySmall, color = if (s.attention) c.amber else c.t1, modifier = Modifier.weight(1f, fill = false))
                            s.duration?.let { Text(it, style = BrainType.mono, color = c.t3) }
                        }
                    }
                }
            }
        }
    }
}

/**
 * [BrainStepsPill] with free rows (ERI Chat: reasoning that expands, grouped
 * tool calls…) under the same pill and 1 px timeline border; [leading] replaces
 * the pill's icon (e.g. a spinner while a step runs).
 */
@Composable
fun BrainStepsPill(
    label: String,
    expanded: Boolean,
    onToggle: () -> Unit,
    modifier: Modifier = Modifier,
    leading: (@Composable () -> Unit)? = null,
    content: @Composable ColumnScope.() -> Unit,
) {
    val c = BrainTheme.colors
    Column(modifier, verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Row(
            Modifier.height(32.dp).clip(CircleShape).border(1.dp, c.line2, CircleShape)
                .clickable(role = Role.Button, onClick = onToggle)
                .semantics { stateDescription = if (expanded) "aperto" else "chiuso" }
                .padding(start = 10.dp, end = 12.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            if (leading != null) leading() else Icon(Icons.Rounded.AccountTree, null, tint = c.t2, modifier = Modifier.size(17.dp))
            Text(label, style = BrainType.label, color = c.t2, maxLines = 1)
            Icon(if (expanded) Icons.Rounded.ExpandLess else Icons.Rounded.ExpandMore, null, tint = c.t3, modifier = Modifier.size(18.dp))
        }
        AnimatedVisibility(expanded, enter = expandVertically() + fadeIn(), exit = shrinkVertically() + fadeOut()) {
            Row(Modifier.padding(start = 12.dp).height(IntrinsicSize.Min)) {
                Box(Modifier.width(1.dp).fillMaxHeight().background(c.line2))
                Column(Modifier.padding(start = 16.dp), verticalArrangement = Arrangement.spacedBy(2.dp), content = content)
            }
        }
    }
}

