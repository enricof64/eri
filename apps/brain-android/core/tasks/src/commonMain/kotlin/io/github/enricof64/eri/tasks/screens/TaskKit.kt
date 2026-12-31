// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.tasks.screens

import io.github.enricof64.eri.ui.theme.Radii
import androidx.compose.material.icons.rounded.WarningAmber
import io.github.enricof64.eri.ui.components.EriOrb
import io.github.enricof64.eri.ui.components.OrbMode
import io.github.enricof64.eri.ui.components.OrbStyle
import io.github.enricof64.eri.tasks.resources.empty_title
import io.github.enricof64.eri.tasks.resources.empty_hint
import androidx.compose.animation.animateColorAsState
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.tween
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Check
import androidx.compose.material.icons.rounded.Menu
import androidx.compose.material3.IconButton
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.drawWithContent
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.RoundRect
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.drawscope.clipRect
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.tasks.data.LocalList
import io.github.enricof64.eri.ui.theme.BrainPalette
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.tasks.resources.Res
import io.github.enricof64.eri.tasks.resources.menu
import org.jetbrains.compose.resources.stringResource

// ERI Task's pieces of the redesign v1 (handoff «ERI Task»), on top of the shared design system and used by Android and
// iOS alike (SPEC 509): round task checkbox, square shopping checkbox, the grouped card drawn row by row (so a LazyColumn
// can still reorder rows), screen title with the day's progress.

/** The palette colour of a [ListAccent]. */
fun BrainPalette.accent(a: ListAccent): Color = when (a) {
    ListAccent.AMBER -> amber
    ListAccent.LILAC -> lilac
    ListAccent.AQUA -> aqua
    ListAccent.ROSE -> rose
    ListAccent.NEUTRAL -> t2
}

/** The dot colour of a list (data colour: the list's own colour folded onto the accents). */
@Composable
fun listDot(list: LocalList?): Color =
    if (list == null) BrainTheme.colors.t2 else BrainTheme.colors.accent(ListAccents.of(list.color, list.name))

/**
 * Round checkbox (22 dp rows, 24 the sheet, 18 sub-steps): border t3 (rose
 * for a high-priority task), filled t1 with a bg tick when done.
 */
@Composable
fun RoundCheck(
    checked: Boolean,
    onClick: (() -> Unit)?,
    modifier: Modifier = Modifier,
    size: Dp = 22.dp,
    urgent: Boolean = false,
    description: String? = null,
) {
    val c = BrainTheme.colors
    val bg by animateColorAsState(if (checked) c.t1 else Color.Transparent, tween(200), label = "checkBg")
    val bd = if (checked) c.t1 else if (urgent) c.rose else c.t3
    val tick by animateFloatAsState(if (checked) 1f else 0f, tween(200), label = "tick")
    Box(
        modifier.size(size).clip(CircleShape).background(bg).border(1.5.dp, bd, CircleShape)
            .then(if (onClick != null) Modifier.clickable(role = Role.Checkbox, onClick = onClick) else Modifier)
            .semantics {
                if (description != null) contentDescription = description
                stateDescription = if (checked) "✓" else "○"
            },
        contentAlignment = Alignment.Center,
    ) {
        Icon(Icons.Rounded.Check, null, tint = c.bg.copy(alpha = tick), modifier = Modifier.size(size * 0.68f))
    }
}

/** Square checkbox of a shopping tile: 20 dp, radius 6. */
@Composable
fun SquareCheck(checked: Boolean, modifier: Modifier = Modifier, size: Dp = 20.dp) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(Radii.tag)
    val bg by animateColorAsState(if (checked) c.t1 else Color.Transparent, tween(200), label = "sqBg")
    Box(
        modifier.size(size).clip(shape).background(bg).border(1.5.dp, if (checked) c.t1 else c.t3, shape),
        contentAlignment = Alignment.Center,
    ) {
        if (checked) Icon(Icons.Rounded.Check, null, tint = c.bg, modifier = Modifier.size(size * 0.75f))
    }
}

/**
 * One row of a grouped card (radius 20, s1, 1 px `line` border, dividers
 * between rows), drawn by the row itself: the first row has the top
 * corners, the last the bottom ones, the others only the side borders.
 */
fun Modifier.cardSegment(
    first: Boolean,
    last: Boolean,
    fill: Color,
    line: Color,
    radius: Dp = 20.dp,
    dividerInset: Dp = 14.dp,
): Modifier = this
    .clip(RoundedCornerShape(topStart = if (first) radius else 0.dp, topEnd = if (first) radius else 0.dp,
        bottomStart = if (last) radius else 0.dp, bottomEnd = if (last) radius else 0.dp))
    .background(fill)
    .drawWithContent {
        drawContent()
        val r = radius.toPx()
        val sw = 1.dp.toPx()
        val h = sw / 2
        // a rounded rect taller than the row where it continues: only its visible part is drawn
        val top = if (first) h else -r * 2
        val bottom = if (last) size.height - h else size.height + r * 2
        val path = Path().apply {
            addRoundRect(RoundRect(h, top, size.width - h, bottom, CornerRadius(r - h, r - h)))
        }
        clipRect { drawPath(path, line, style = Stroke(sw)) }
        if (!last) {
            val inset = dividerInset.toPx()
            drawLine(line, Offset(inset, size.height - h), Offset(size.width - inset, size.height - h), sw)
        }
    }

/** Mono overline of a group («IN RITARDO», «OGGI», «FRUTTA E VERDURA»). */
@Composable
fun GroupOverline(text: String, modifier: Modifier = Modifier, color: Color = BrainTheme.colors.t3) {
    Text(text.uppercase(), style = BrainType.overline, color = color,
        modifier = modifier.padding(start = 4.dp, end = 4.dp, top = 6.dp, bottom = 4.dp))
}

/**
 * Screen title 30 + subtitle 13.5 (t2); [progress] (0..1) = the 4 dp bar of
 * «Oggi» (amber → lilac → aqua).
 */
@Composable
fun ScreenHeading(title: String, subtitle: String?, modifier: Modifier = Modifier, progress: Float? = null,
                  subtitleClick: (() -> Unit)? = null) {
    val c = BrainTheme.colors
    Column(modifier.fillMaxWidth().padding(start = 20.dp, end = 20.dp, top = 2.dp, bottom = 14.dp),
        verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Text(title, style = BrainType.screenTitle, color = c.t1)
        if (subtitle != null) Text(subtitle, style = BrainType.bodySmall.copy(fontSize = BrainType.bodySmall.fontSize * 0.965f),
            color = c.t2, modifier = if (subtitleClick != null) Modifier.clickable(onClick = subtitleClick) else Modifier)
        if (progress != null) {
            val p by animateFloatAsState(progress.coerceIn(0f, 1f), tween(400), label = "progress")
            Box(Modifier.padding(top = 8.dp).fillMaxWidth().height(4.dp).clip(RoundedCornerShape(Radii.bar)).background(c.s3)) {
                Box(Modifier.fillMaxWidth(p).height(4.dp).clip(RoundedCornerShape(Radii.bar))
                    .background(Brush.horizontalGradient(listOf(c.amber, c.lilac, c.aqua))))
            }
        }
    }
}

/** A small chip of the quick-add line and of the sheet: icon tinted with data colour + label. */
@Composable
fun MetaChip(label: String, icon: androidx.compose.ui.graphics.vector.ImageVector?, tint: Color, modifier: Modifier = Modifier,
             outlined: Boolean = false, height: Dp = 24.dp, onClick: (() -> Unit)? = null, dot: Boolean = false) {
    val c = BrainTheme.colors
    Row(
        modifier.height(height).clip(CircleShape)
            .then(if (outlined) Modifier.border(1.dp, c.line2, CircleShape) else Modifier.background(c.s2))
            .then(if (onClick != null) Modifier.clickable(onClick = onClick) else Modifier)
            .padding(horizontal = if (outlined) 12.dp else 9.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(if (outlined) 6.dp else 4.dp),
    ) {
        if (dot) Box(Modifier.size(8.dp).clip(CircleShape).background(tint))
        else if (icon != null) Icon(icon, null, tint = tint, modifier = Modifier.size(if (outlined) 16.dp else 14.dp))
        Text(label, style = if (outlined) BrainType.label else BrainType.label.copy(fontSize = BrainType.label.fontSize * 0.92f),
            color = c.t1, maxLines = 1)
    }
}

/** The 56 dp bar of every screen: menu on the left, actions on the right. */
@Composable
fun TaskTopBar(onMenu: () -> Unit, modifier: Modifier = Modifier, actions: @Composable () -> Unit = {}) {
    val c = BrainTheme.colors
    Row(modifier.fillMaxWidth().statusBarsPadding().height(56.dp).padding(horizontal = 8.dp), verticalAlignment = Alignment.CenterVertically) {
        IconButton(onClick = onMenu, modifier = Modifier.size(44.dp)) {
            Icon(Icons.Rounded.Menu, stringResource(Res.string.menu), tint = c.t1, modifier = Modifier.size(23.dp))
        }
        Spacer(Modifier.weight(1f))
        actions()
    }
}

/** Offline / not linked: a quiet card under the title. */
@Composable
fun Banner(text: String) {
    val c = BrainTheme.colors
    Row(
        Modifier.padding(start = 16.dp, end = 16.dp, bottom = 14.dp).fillMaxWidth().clip(RoundedCornerShape(Radii.field)).background(c.s2)
            .padding(horizontal = 14.dp, vertical = 10.dp),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        Icon(Icons.Rounded.WarningAmber, null, tint = c.t2, modifier = Modifier.size(18.dp))
        Text(text, style = BrainType.meta, color = c.t2)
    }
}

/** Orb 80 + «Nothing here» + how to add one. */
@Composable
fun EmptyState(hint: String?) {
    val c = BrainTheme.colors
    Column(
        Modifier.fillMaxWidth().padding(horizontal = 20.dp, vertical = 60.dp), horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        EriOrb(size = 80.dp, mode = OrbMode.IDLE, style = OrbStyle(core = 0.56f, halo = false))
        Text(stringResource(Res.string.empty_title), style = BrainType.cardTitle.copy(fontSize = BrainType.cardTitle.fontSize * 1.1f), color = c.t1)
        Text(hint ?: stringResource(Res.string.empty_hint), style = BrainType.meta.copy(fontSize = BrainType.meta.fontSize * 1.04f), color = c.t3)
    }
}
