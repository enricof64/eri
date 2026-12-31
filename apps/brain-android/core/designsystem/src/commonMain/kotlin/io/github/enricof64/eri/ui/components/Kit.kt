// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.ui.components

import androidx.compose.animation.animateColorAsState
import androidx.compose.animation.core.animateDpAsState
import androidx.compose.animation.core.tween
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.RowScope
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Search
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.minimumInteractiveComponentSize
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.unit.Density
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.text.TextRange
import androidx.compose.ui.text.input.TextFieldValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.shadow
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Elevation
import io.github.enricof64.eri.ui.theme.Radii
import io.github.enricof64.eri.ui.theme.TouchTarget

// Shared components of design system v1 (DESIGN.md «Components to share»).
// Monochrome: colour only from data (dots, rings, sparklines) and the orb.

/** The four card looks (web `.card`, `.card--subtle`, `.card--panel`, `.card--raised`). */
enum class CardTone { Default, Subtle, Panel, Raised }

/**
 * Card: radius 22, padding 16×18, 1 px border. [tone] picks the look: Default = s1 + `line`
 * (flat, as before); Subtle = no fill; Panel = s2 fill (a page section); Raised = `line2` border + shadow.
 */
@Composable
fun BrainCard(
    modifier: Modifier = Modifier,
    onClick: (() -> Unit)? = null,
    padding: PaddingValues = PaddingValues(horizontal = 18.dp, vertical = 16.dp),
    tone: CardTone = CardTone.Default,
    onClickLabel: String? = null,
    content: @Composable ColumnScope.() -> Unit,
) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(Radii.card)
    val fill = when (tone) { CardTone.Subtle -> Color.Transparent; CardTone.Panel -> c.s2; else -> c.s1 }
    val border = if (tone == CardTone.Raised) c.line2 else c.line
    Column(
        modifier.fillMaxWidth()
            .then(if (tone == CardTone.Raised) Modifier.shadow(Elevation.e2, shape, clip = false) else Modifier)
            .clip(shape).background(fill).border(1.dp, border, shape)
            .then(if (onClick != null) Modifier.clickable(onClickLabel = onClickLabel, role = Role.Button, onClick = onClick) else Modifier)
            .padding(padding),
        content = content,
    )
}

/** Card header: 20 dp icon (t2) + 14.5 title + optional trailing (chevron, count). */
@Composable
fun BrainCardHeader(title: String, icon: ImageVector? = null, trailing: (@Composable RowScope.() -> Unit)? = null) {
    val c = BrainTheme.colors
    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
        if (icon != null) Icon(icon, null, tint = c.t2, modifier = Modifier.size(20.dp))
        Text(title, style = BrainType.cardTitle, color = c.t1, modifier = Modifier.weight(1f), maxLines = 1, overflow = TextOverflow.Ellipsis)
        trailing?.invoke(this)
    }
}

/** List row (Memorie, Contatti): no card, 1 px divider, 13–16 vertical, 20 margin. */
@Composable
fun BrainListRow(
    title: String,
    modifier: Modifier = Modifier,
    meta: String? = null,
    leading: (@Composable () -> Unit)? = null,
    trailing: (@Composable () -> Unit)? = null,
    divider: Boolean = true,
    onClick: (() -> Unit)? = null,
    metaMaxLines: Int = 1,
) {
    val c = BrainTheme.colors
    Column(modifier.fillMaxWidth().then(if (onClick != null) Modifier.clickable(onClick = onClick) else Modifier)) {
        Row(
            Modifier.fillMaxWidth().padding(horizontal = 20.dp, vertical = 14.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            leading?.invoke()
            Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                Text(title, style = BrainType.body.copy(fontSize = BrainType.body.fontSize * 1.033f), color = c.t1)
                if (meta != null) Text(meta, style = BrainType.meta, color = c.t3, maxLines = metaMaxLines, overflow = TextOverflow.Ellipsis)
            }
            trailing?.invoke()
        }
        if (divider) HorizontalDivider(Modifier.padding(horizontal = 20.dp), thickness = 1.dp, color = c.line)
    }
}

/** A coloured data dot (category, calendar, status). */
@Composable
fun DataDot(color: Color, modifier: Modifier = Modifier, size: Dp = 6.dp) {
    Box(modifier.size(size).clip(CircleShape).background(color))
}

/** Chip: pill, 32 high. Inactive = outline line2 + t2; active = filled t1 with bg text. */
@Composable
fun BrainChip(
    label: String,
    selected: Boolean,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    icon: ImageVector? = null,
    dot: Color? = null,
) {
    val c = BrainTheme.colors
    val bg by animateColorAsState(if (selected) c.t1 else Color.Transparent, tween(200), label = "chipBg")
    val fg = if (selected) c.bg else c.t2
    // the pill is drawn 32 dp high; the touch target is 48 dp (the outer box), so the look stays and the tap gets easier
    Box(
        modifier.minimumInteractiveComponentSize().clip(CircleShape)
            .clickable(role = Role.Checkbox, onClick = onClick)
            .semantics { this.selected = selected },
        contentAlignment = Alignment.Center,
    ) {
        Row(
            Modifier.height(32.dp).clip(CircleShape).background(bg)
                .border(1.dp, if (selected) c.t1 else c.line2, CircleShape)
                .padding(horizontal = 13.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            if (dot != null) DataDot(dot)
            if (icon != null) Icon(icon, null, tint = fg, modifier = Modifier.size(16.dp))
            Text(label, style = BrainType.label, color = fg, maxLines = 1)
        }
    }
}

/** Segmented control: s2 track, pill; the active thumb is s1 with a soft shadow. */
@Composable
fun BrainSegmented(options: List<String>, selected: Int, onSelect: (Int) -> Unit, modifier: Modifier = Modifier,
                   height: Dp = TouchTarget.min, enabled: Boolean = true) {
    val c = BrainTheme.colors
    // 48 dp minimum target; the track grows with the font scale so a label is never clipped
    val scaled = maxOf(height, (14f * LocalDensity.current.fontScale + 20f).dp)
    BoxWithConstraints(modifier.fillMaxWidth().height(scaled).clip(CircleShape).background(c.s2).padding(4.dp)) {
        val n = options.size.coerceAtLeast(1)
        val w = maxWidth / n
        val x by animateDpAsState(w * selected.coerceIn(0, n - 1), tween(220), label = "thumb")
        Box(
            Modifier.offset(x = x).width(w).fillMaxHeight()
                .shadow(if (c.isDark) 0.dp else 3.dp, CircleShape, clip = false)
                .clip(CircleShape).background(c.s1),
        )
        Row(Modifier.fillMaxWidth().fillMaxHeight()) {
            options.forEachIndexed { i, label ->
                Box(
                    Modifier.weight(1f).fillMaxHeight().clip(CircleShape)
                        .clickable(enabled = enabled, role = Role.Tab) { onSelect(i) }
                        .semantics { this.selected = i == selected },
                    contentAlignment = Alignment.Center,
                ) { Text(label, style = BrainType.label, color = if (i == selected) c.t1 else c.t2, maxLines = 1) }
            }
        }
    }
}

/** Search field: pill, at least 46 high (it grows with larger text) (pass [height] for a denser variant, e.g. 42 dp on Fold), s2, no border. */
@Composable
fun BrainSearchField(
    value: String,
    onValueChange: (String) -> Unit,
    placeholder: String,
    modifier: Modifier = Modifier,
    height: Dp = 46.dp,
) {
    val c = BrainTheme.colors
    Row(
        modifier.fillMaxWidth().heightIn(min = height).clip(CircleShape).background(c.s2).padding(horizontal = 16.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        Icon(Icons.Rounded.Search, null, tint = c.t3, modifier = Modifier.size(20.dp))
        Box(Modifier.weight(1f), contentAlignment = Alignment.CenterStart) {
            // the placeholder follows the field's own text (the hoisted value can be a frame behind)
            // The field keeps its own TextFieldValue (text AND caret). A String-valued BasicTextField whose value comes back
            // from a ViewModel one frame late lost the caret on iOS: typing «gro» gave «rog». The hoisted [value] only wins
            // when it is a real outside change (the clear button), not an echo of what was just typed.
            var field by remember { mutableStateOf(TextFieldValue(value)) }
            // what the field sent up and the hoisted value has not echoed back yet: each echo is consumed when it arrives
            var pending by remember { mutableStateOf(emptyList<String>()) }
            LaunchedEffect(value) {
                val i = pending.indexOf(value)
                if (i >= 0) pending = pending.drop(i + 1)
                else if (value != field.text) { field = TextFieldValue(value, TextRange(value.length)); pending = emptyList() }
            }
            BasicTextField(
                field, { new ->
                    val changed = new.text != field.text
                    field = new
                    if (changed) { pending = (pending + new.text).takeLast(16); onValueChange(new.text) }
                }, singleLine = true,
                textStyle = BrainType.body.copy(color = c.t1),
                cursorBrush = SolidColor(c.t1),
                modifier = Modifier.fillMaxWidth().semantics { contentDescription = placeholder },
            )
        }
    }
}

/** Badge: t1 fill (or [color]), bg text, 18 high; nothing at zero, 99+ above. */
@Composable
fun BrainBadge(count: Int, modifier: Modifier = Modifier, height: Dp = 18.dp, color: Color = BrainTheme.colors.t1) {
    if (count <= 0) return
    val c = BrainTheme.colors
    Box(
        modifier.height(height).widthIn(min = height).clip(CircleShape).background(color).padding(horizontal = 5.dp),
        contentAlignment = Alignment.Center,
    ) { Text(if (count > 99) "99+" else count.toString(), style = BrainType.navLabel.copy(fontSize = BrainType.navLabel.fontSize * 0.95f), color = c.bg, maxLines = 1) }
}

/** Ring: 270° arc (gap at the bottom), stroke 5, rounded caps; track s3, progress in [color]. */
@Composable
fun BrainRing(
    progress: Float,
    color: Color,
    modifier: Modifier = Modifier,
    size: Dp = 76.dp,
    stroke: Dp = 5.dp,
    center: (@Composable () -> Unit)? = null,
) {
    val track = BrainTheme.colors.s3
    Box(modifier.size(size), contentAlignment = Alignment.Center) {
        Canvas(Modifier.size(size)) {
            val w = stroke.toPx()
            val inset = w / 2f + (this.size.minDimension * 0.1f)
            val sz = Size(this.size.width - inset * 2, this.size.height - inset * 2)
            val tl = Offset(inset, inset)
            val st = Stroke(width = w, cap = StrokeCap.Round)
            drawArc(track, startAngle = 135f, sweepAngle = 270f, useCenter = false, topLeft = tl, size = sz, style = st)
            val p = RingMath.sweep(progress)
            if (p > 0f) drawArc(color, startAngle = 135f, sweepAngle = p, useCenter = false, topLeft = tl, size = sz, style = st)
        }
        center?.invoke()
    }
}

/** Pure maths of [BrainRing] and [BrainSparkline] (unit-tested). */
object RingMath {
    /** Degrees of the 270° arc filled by [progress] (clamped 0..1, NaN = 0). */
    fun sweep(progress: Float): Float = if (progress.isNaN()) 0f else 270f * progress.coerceIn(0f, 1f)

    /** y (0 = top, 1 = bottom) of [v] between [min] and [max] with a flat line in the middle. */
    fun norm(v: Double, min: Double, max: Double): Float = if (max - min < 1e-9) 0.5f else (1.0 - (v - min) / (max - min)).toFloat()
}

/** Sparkline: 1.6 dp line in [color], round joins, a dot at the last value. */
@Composable
fun BrainSparkline(values: List<Double>, color: Color, modifier: Modifier = Modifier.size(104.dp, 40.dp), endDot: Boolean = true) {
    Canvas(modifier) {
        if (values.size < 2) return@Canvas
        val mn = values.min()
        val mx = values.max()
        val pad = 4.dp.toPx()
        val h = size.height - pad * 2
        val stepX = size.width / (values.size - 1)
        val path = Path()
        values.forEachIndexed { i, v ->
            val x = i * stepX
            val y = pad + RingMath.norm(v, mn, mx) * h
            if (i == 0) path.moveTo(x, y) else path.lineTo(x, y)
        }
        drawPath(path, color, style = Stroke(width = 1.6.dp.toPx(), join = StrokeJoin.Round, cap = StrokeCap.Round))
        if (endDot) drawCircle(color, 2.6.dp.toPx(), Offset((values.size - 1) * stepX, pad + RingMath.norm(values.last(), mn, mx) * h))
    }
}

/** One slot of [BrainNavBar]. */
data class NavSlot(val label: String, val icon: ImageVector, val selectedIcon: ImageVector = icon, val badge: Int = 0)

/**
 * The nav bar of the apps: glass (bg 86–88 %), 78 dp, 1 px top `line`;
 * slots left and right of a 96 dp centre that holds [center] (the orb), which
 * rises 30 dp above the bar (the composable is 30 dp taller than the bar). Active slot: t1 + filled icon; inactive: t3.
 */
@Composable
fun BrainNavBar(
    left: List<NavSlot>,
    right: List<NavSlot>,
    selected: Int?,
    onSelect: (Int) -> Unit,
    centerLabel: String,
    centerSelected: Boolean,
    modifier: Modifier = Modifier,
    bottomInset: Dp = 0.dp,
    center: @Composable () -> Unit,
) {
    val c = BrainTheme.colors
    Box(modifier.fillMaxWidth()) {
        // the orb rises 30 dp above the bar: the transparent strip above is not a touch target
        Column(Modifier.fillMaxWidth().padding(top = 30.dp).background(c.glass)) {
            HorizontalDivider(thickness = 1.dp, color = c.line)
            Row(Modifier.fillMaxWidth().height(77.dp).padding(start = 8.dp, end = 8.dp, bottom = 10.dp), verticalAlignment = Alignment.CenterVertically) {
                left.forEachIndexed { i, s -> NavItem(s, selected == i, Modifier.weight(1f)) { onSelect(i) } }
                Spacer(Modifier.width(96.dp))
                right.forEachIndexed { i, s -> NavItem(s, selected == left.size + i, Modifier.weight(1f)) { onSelect(left.size + i) } }
            }
            Spacer(Modifier.height(bottomInset))
        }
        val d = LocalDensity.current
        CompositionLocalProvider(LocalDensity provides Density(d.density, navLabelFontScale(d.fontScale))) {
            Text(
                centerLabel, style = BrainType.navLabel, color = if (centerSelected) c.t1 else c.t3,
                modifier = Modifier.align(Alignment.BottomCenter).padding(bottom = bottomInset + 6.dp),
            )
        }
        Box(Modifier.align(Alignment.TopCenter)) { center() }
    }
}

@Composable
private fun NavItem(s: NavSlot, selected: Boolean, modifier: Modifier, onClick: () -> Unit) {
    val c = BrainTheme.colors
    val fg = if (selected) c.t1 else c.t3
    Column(
        modifier.clip(RoundedCornerShape(16.dp)).clickable(role = Role.Tab, onClick = onClick)
            .semantics { this.selected = selected }.padding(vertical = 6.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.spacedBy(4.dp),
    ) {
        Box {
            Icon(if (selected) s.selectedIcon else s.icon, null, tint = fg, modifier = Modifier.size(23.dp))
            if (s.badge > 0) BrainBadge(s.badge, Modifier.align(Alignment.TopEnd).offset(x = 10.dp, y = (-6).dp), height = 16.dp)
        }
        // Large accessibility text sizes: the label scale is capped so a word is never cut («Memori»); the icon and the 48 dp+ target stay.
        val d = LocalDensity.current
        CompositionLocalProvider(LocalDensity provides Density(d.density, navLabelFontScale(d.fontScale))) {
            Text(s.label, style = BrainType.navLabel, color = fg, maxLines = 1, softWrap = false)
        }
    }
}

/**
 * The glass bottom bar for an app with two to five destinations and no centre action (ERI Files): the same surface, hairline,
 * slot anatomy and label scale cap as [BrainNavBar], without the orb. Insets for the system navigation bar are applied here.
 */
@Composable
fun BrainTabBar(slots: List<NavSlot>, selected: Int, onSelect: (Int) -> Unit, modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    Column(modifier.fillMaxWidth().background(c.glass)) {
        HorizontalDivider(thickness = 1.dp, color = c.line)
        Row(
            Modifier.fillMaxWidth().navigationBarsPadding().heightIn(min = 64.dp).padding(horizontal = 8.dp, vertical = 4.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            slots.forEachIndexed { i, s -> NavItem(s, selected == i, Modifier.weight(1f)) { onSelect(i) } }
        }
    }
}

/** The font scale the bottom-bar labels are allowed (a 4-5 slot bar has ~70 dp per slot; beyond this a word would not fit). */
const val NAV_LABEL_MAX_FONT_SCALE = 1.3f

fun navLabelFontScale(systemScale: Float): Float = systemScale.coerceAtMost(NAV_LABEL_MAX_FONT_SCALE)

/** Outline icon button (38 dp, line2) — Agenda prev/next and the like. */
@Composable
fun BrainOutlineIconButton(icon: ImageVector, contentDescription: String, onClick: () -> Unit, modifier: Modifier = Modifier, size: Dp = 38.dp) {
    val c = BrainTheme.colors
    // drawn at [size]; the touch target is at least 48 dp
    Box(
        modifier.minimumInteractiveComponentSize().clip(CircleShape)
            .clickable(role = Role.Button, onClick = onClick).semantics { this.contentDescription = contentDescription },
        contentAlignment = Alignment.Center,
    ) {
        Box(Modifier.size(size).clip(CircleShape).border(BorderStroke(1.dp, c.line2), CircleShape), contentAlignment = Alignment.Center) {
            Icon(icon, null, tint = c.t1, modifier = Modifier.size(20.dp))
        }
    }
}

/** Tile of the «Altro» grid: radius 20, min 128 high (all tiles of a row end up equal: the grid does not equalise them), icon top-left, badge top-right, title + subtitle. */
@Composable
fun BrainTile(title: String, subtitle: String, icon: ImageVector, onClick: () -> Unit, modifier: Modifier = Modifier, badge: Int = 0) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(Radii.tile)
    Column(
        modifier.fillMaxWidth().heightIn(min = 128.dp).clip(shape).background(c.s1).border(1.dp, c.line, shape)
            .clickable(role = Role.Button, onClick = onClick).padding(14.dp),
        verticalArrangement = Arrangement.SpaceBetween,
    ) {
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            Icon(icon, null, tint = c.t2, modifier = Modifier.size(22.dp))
            Spacer(Modifier.weight(1f))
            BrainBadge(badge)
        }
        Spacer(Modifier.height(18.dp))
        Column(verticalArrangement = Arrangement.spacedBy(3.dp)) {
            Text(title, style = BrainType.cardTitle.copy(fontSize = BrainType.cardTitle.fontSize * 1.035f), color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
            Text(subtitle, style = BrainType.meta, color = c.t3, maxLines = 2, overflow = TextOverflow.Ellipsis)
        }
    }
}

/** Overline label: Mono 11, tracking 0.08em, UPPERCASE, t3. */
@Composable
fun Overline(text: String, modifier: Modifier = Modifier, color: Color = BrainTheme.colors.t3) {
    Text(text.uppercase(), style = BrainType.overline, color = color, modifier = modifier)
}
