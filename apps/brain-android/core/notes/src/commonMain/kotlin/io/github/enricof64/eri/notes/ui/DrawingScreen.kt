// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.notes.ui

import io.github.enricof64.eri.ui.theme.Radii
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.Redo
import androidx.compose.material.icons.automirrored.rounded.Undo
import androidx.compose.material.icons.rounded.BorderColor
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.Draw
import androidx.compose.material.icons.rounded.PanTool
import androidx.compose.material.icons.rounded.TouchApp
import androidx.compose.material.icons.rounded.UnfoldMore
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.graphics.vector.path
import androidx.compose.ui.input.pointer.PointerId
import androidx.compose.ui.input.pointer.PointerType
import androidx.compose.ui.input.pointer.changedToDown
import androidx.compose.ui.input.pointer.isSecondaryPressed
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.notes.ink.InkAction
import io.github.enricof64.eri.notes.ink.InkDoc
import io.github.enricof64.eri.notes.ink.InkEditor
import io.github.enricof64.eri.notes.ink.InkInputPolicy
import io.github.enricof64.eri.notes.ink.InkPalette
import io.github.enricof64.eri.notes.ink.InkStroke
import io.github.enricof64.eri.notes.ink.InkTool
import io.github.enricof64.eri.notes.ink.PointerKind
import io.github.enricof64.eri.notes.ink.drawInkStroke
import io.github.enricof64.eri.notes.ink.renderInkSheet
import io.github.enricof64.eri.notes.resources.*
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import kotlin.math.hypot
import kotlin.math.min
import org.jetbrains.compose.resources.stringResource

/**
 * The drawing sheet (SPEC §24.7), full screen over the note: pen (pressure),
 * highlighter, eraser (whole strokes), colors, three sizes, undo / redo, more
 * room below. A stylus draws and its side button erases; once a stylus has
 * been seen a finger or a palm no longer inks (palm rejection), unless finger
 * drawing is turned back on. The sheet fits the screen (no scrolling while
 * drawing): a drawing made on the cover screen looks the same unfolded.
 *
 * One screen for Android and iOS (SPEC §504): it was `DrawingEditor` in :app-notes; the strokes are painted by [drawInkStroke] /
 * [renderInkSheet] (the common twin of Android's `InkRender`, which stays for the PNG).
 *
 * [onChange] after every stroke (a draft on disk: a closed app loses nothing),
 * [onDone] saves, [onDiscard] closes without saving.
 */
@Composable
fun DrawingScreen(
    initial: InkDoc,
    saving: Boolean,
    onDone: (InkDoc) -> Unit,
    onDiscard: () -> Unit,
    modifier: Modifier = Modifier,
    /** Whether a stylus was seen on this device before (the platform remembers it): a finger then no longer inks. */
    stylusKnown: Boolean = false,
    onStylusSeen: () -> Unit = {},
    /** After every stroke: the platform can keep a draft, so a closed app loses nothing. */
    onChange: (InkDoc) -> Unit = {},
    /** The platform's back gesture: Android passes `{ h -> BackHandler(onBack = h) }`, iOS has none (the close button). */
    backHandler: @Composable (onBack: () -> Unit) -> Unit = {},
) {
    val c = BrainTheme.colors
    val editor = remember { InkEditor(initial) }
    var rev by remember { mutableIntStateOf(0) }
    var tool by remember { mutableStateOf(InkTool.PEN) }
    var penColor by remember { mutableStateOf(InkPalette.pen[0]) }
    var hlColor by remember { mutableStateOf(InkPalette.highlighter[0]) }
    var penSize by remember { mutableIntStateOf(1) }
    var hlSize by remember { mutableIntStateOf(1) }
    val policy = remember { InkInputPolicy(stylusKnown) }
    var fingerDraws by remember { mutableStateOf(policy.fingerDraws) }
    var stylusSeen by remember { mutableStateOf(policy.stylusSeen) }
    var confirmDiscard by remember { mutableStateOf(false) }

    fun close() = if (editor.changed) confirmDiscard = true else onDiscard()
    backHandler { close() }

    Column(modifier.fillMaxSize().background(c.bg).statusBarsPadding().navigationBarsPadding()) {
        // top bar: close · title (wide screens) · finger / more room · undo / redo · done
        BoxWithConstraints(Modifier.fillMaxWidth()) {
        val wideBar = maxWidth >= 520.dp
        Row(Modifier.fillMaxWidth().height(56.dp).padding(horizontal = 4.dp), verticalAlignment = Alignment.CenterVertically) {
            IconButton(onClick = ::close) { Icon(Icons.Rounded.Close, stringResource(Res.string.drawing_close), tint = c.t1) }
            if (wideBar) Text(stringResource(Res.string.drawing), style = BrainType.cardTitle, color = c.t1, modifier = Modifier.padding(start = 4.dp))
            Spacer(Modifier.weight(1f))
            if (stylusSeen) {
                // palm rejection on/off: shown once a stylus has drawn here
                IconButton(onClick = { fingerDraws = !fingerDraws; policy.fingerDraws = fingerDraws }) {
                    Icon(if (fingerDraws) Icons.Rounded.TouchApp else Icons.Rounded.PanTool,
                        stringResource(if (fingerDraws) Res.string.drawing_finger_on else Res.string.drawing_finger_off),
                        tint = if (fingerDraws) c.t1 else c.t3)
                }
            }
            IconButton(onClick = { if (editor.grow()) { rev++; onChange(editor.doc()) } }) {
                Icon(Icons.Rounded.UnfoldMore, stringResource(Res.string.drawing_more_room), tint = c.t1)
            }
            IconButton(onClick = { editor.undo(); rev++; onChange(editor.doc()) }, enabled = rev >= 0 && editor.canUndo) {
                Icon(Icons.AutoMirrored.Rounded.Undo, stringResource(Res.string.drawing_undo), tint = if (editor.canUndo) c.t1 else c.t3)
            }
            IconButton(onClick = { editor.redo(); rev++; onChange(editor.doc()) }, enabled = rev >= 0 && editor.canRedo) {
                Icon(Icons.AutoMirrored.Rounded.Redo, stringResource(Res.string.drawing_redo), tint = if (editor.canRedo) c.t1 else c.t3)
            }
            Spacer(Modifier.width(6.dp))
            Box(
                Modifier.height(38.dp).clip(CircleShape).background(if (saving) c.s2 else c.t1)
                    .clickable(enabled = !saving, role = Role.Button) { onDone(editor.doc()) }.padding(horizontal = 16.dp),
                contentAlignment = Alignment.Center,
            ) {
                if (saving) CircularProgressIndicator(Modifier.size(16.dp), color = c.t2, strokeWidth = 2.dp)
                else Text(stringResource(Res.string.drawing_done), style = BrainType.label, color = c.bg)
            }
        }
        }

        // the sheet, fitted to the space left
        BoxWithConstraints(Modifier.weight(1f).fillMaxWidth().padding(horizontal = 12.dp, vertical = 6.dp), contentAlignment = Alignment.Center) {
            val density = LocalDensity.current
            val boxW = with(density) { maxWidth.toPx() }
            val boxH = with(density) { maxHeight.toPx() }
            // a new sheet: the shape of the space it gets (once, before the first stroke)
            LaunchedEffect(boxW, boxH) {
                if (boxW > 0 && editor.fitHeight((editor.width * boxH / boxW).toInt())) rev++
            }
            val h = rev.let { editor.height }
            val scale = min(boxW / editor.width, boxH / h)
            val sheetW = with(density) { (editor.width * scale).toDp() }
            val sheetH = with(density) { (h * scale).toDp() }
            InkSheet(
                editor = editor, rev = rev, scale = scale, policy = policy,
                tool = tool, color = if (tool == InkTool.HIGHLIGHTER) hlColor else penColor,
                size = if (tool == InkTool.HIGHLIGHTER) InkPalette.highlighterSizes[hlSize] else InkPalette.penSizes[penSize],
                onStylus = { stylusSeen = true; fingerDraws = false; onStylusSeen() },
                onChanged = { rev++; onChange(editor.doc()) },
                modifier = Modifier.width(sheetW).height(sheetH),
            )
        }

        // tools · sizes · colors: one row on a wide screen, two on the cover screen
        BoxWithConstraints(Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 8.dp)) {
            val oneRow = maxWidth >= 620.dp
            val tools: @Composable () -> Unit = {
                ToolChip(Icons.Rounded.Draw, stringResource(Res.string.drawing_pen), tool == InkTool.PEN) { tool = InkTool.PEN }
                ToolChip(Icons.Rounded.BorderColor, stringResource(Res.string.drawing_highlighter), tool == InkTool.HIGHLIGHTER) { tool = InkTool.HIGHLIGHTER }
                ToolChip(EraserIcon, stringResource(Res.string.drawing_eraser), tool == InkTool.ERASER) { tool = InkTool.ERASER }
                if (tool != InkTool.ERASER) {
                    Divider()
                    val sizes = if (tool == InkTool.HIGHLIGHTER) InkPalette.highlighterSizes else InkPalette.penSizes
                    sizes.indices.forEach { i ->
                        val sel = if (tool == InkTool.HIGHLIGHTER) hlSize == i else penSize == i
                        SizeDot(i, sel, stringResource(listOf(Res.string.drawing_size_s, Res.string.drawing_size_m, Res.string.drawing_size_l)[i])) {
                            if (tool == InkTool.HIGHLIGHTER) hlSize = i else penSize = i
                        }
                    }
                }
            }
            val colors: @Composable () -> Unit = {
                if (tool != InkTool.ERASER) {
                    val palette = if (tool == InkTool.HIGHLIGHTER) InkPalette.highlighter else InkPalette.pen
                    val current = if (tool == InkTool.HIGHLIGHTER) hlColor else penColor
                    palette.forEachIndexed { i, hex ->
                        ColorDot(hex, selected = hex == current, label = stringResource(Res.string.drawing_color, i + 1)) {
                            if (tool == InkTool.HIGHLIGHTER) hlColor = hex else penColor = hex
                        }
                    }
                }
            }
            val row = Modifier.horizontalScroll(rememberScrollState())
            if (oneRow) {
                Row(row, verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    tools()
                    if (tool != InkTool.ERASER) Divider()
                    colors()
                }
            } else {
                Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    Row(row, verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) { tools() }
                    Row(row.height(36.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) { colors() }
                }
            }
        }
    }

    if (confirmDiscard) {
        AlertDialog(
            onDismissRequest = { confirmDiscard = false },
            containerColor = c.s1,
            title = { Text(stringResource(Res.string.drawing_discard_title)) },
            text = { Text(stringResource(Res.string.drawing_discard_text)) },
            confirmButton = { TextButton(onClick = { confirmDiscard = false; onDiscard() }) { Text(stringResource(Res.string.drawing_discard), color = c.rose) } },
            dismissButton = { TextButton(onClick = { confirmDiscard = false }) { Text(stringResource(Res.string.cancel), color = c.t2) } },
        )
    }
}

/** The paper and its strokes; pointer input in sheet units. */
@Composable
private fun InkSheet(
    editor: InkEditor,
    rev: Int,
    scale: Float,
    policy: InkInputPolicy,
    tool: InkTool,
    color: String,
    size: Float,
    onStylus: () -> Unit,
    onChanged: () -> Unit,
    modifier: Modifier = Modifier,
) {
    val c = BrainTheme.colors
    val live = remember { ArrayList<Float>(512) }
    var liveRev by remember { mutableIntStateOf(0) }
    var liveStyle by remember { mutableStateOf(Triple(InkTool.PEN.id, color, size)) }
    val toolNow by rememberUpdatedState(tool)
    val colorNow by rememberUpdatedState(color)
    val sizeNow by rememberUpdatedState(size)
    val onChangedNow by rememberUpdatedState(onChanged)
    val onStylusNow by rememberUpdatedState(onStylus)
    // the finished strokes, drawn once per change into a bitmap; the live stroke on top each frame
    val layer: ImageBitmap = remember(rev, scale, editor.height) { renderInkSheet(editor.doc(), scale) }
    val shape = RoundedCornerShape(Radii.iconTile)
    val sheetLabel = stringResource(Res.string.drawing_sheet)

    Canvas(
        modifier.clip(shape).border(1.dp, c.line2, shape)
            .semantics { contentDescription = sheetLabel }
            .pointerInput(scale) {
                awaitPointerEventScope {
                    var active: PointerId? = null
                    var action = InkAction.IGNORE
                    var lastX = 0f
                    var lastY = 0f
                    fun unitsOf(o: Offset) = Pair((o.x / scale).coerceIn(0f, editor.width.toFloat()), (o.y / scale).coerceIn(0f, editor.height.toFloat()))
                    fun point(o: Offset, p: Float, force: Boolean = false) {
                        val (x, y) = unitsOf(o)
                        when (action) {
                            InkAction.DRAW -> if (force || hypot(x - lastX, y - lastY) >= 0.6f) {
                                live.add(x); live.add(y); live.add(p)
                                lastX = x; lastY = y
                                liveRev++
                            }
                            InkAction.ERASE -> if (editor.eraseAt(x, y, ERASER_RADIUS)) onChangedNow()
                            InkAction.IGNORE -> Unit
                        }
                    }
                    fun finish() {
                        when (action) {
                            InkAction.DRAW -> {
                                if (live.isNotEmpty()) {
                                    val (t, col, sz) = liveStyle
                                    editor.add(InkStroke(t, col, sz, live.toList()))
                                    live.clear()
                                    liveRev++
                                    onChangedNow()
                                }
                            }
                            InkAction.ERASE -> { editor.endErase(); onChangedNow() }
                            InkAction.IGNORE -> Unit
                        }
                        active = null
                        action = InkAction.IGNORE
                    }
                    while (true) {
                        val ev = awaitPointerEvent()
                        val a = active
                        if (a == null) {
                            for (ch in ev.changes) {
                                if (!ch.changedToDown()) continue
                                val kind = when (ch.type) {
                                    PointerType.Stylus -> PointerKind.STYLUS
                                    PointerType.Eraser -> PointerKind.ERASER
                                    PointerType.Mouse -> PointerKind.MOUSE
                                    else -> PointerKind.TOUCH
                                }
                                val (act, first) = policy.action(kind, ev.buttons.isSecondaryPressed, toolNow)
                                if (first) onStylusNow()
                                if (act == InkAction.IGNORE) continue   // a palm or a finger while the pen is in charge
                                active = ch.id
                                action = act
                                val pressure = if (kind == PointerKind.STYLUS || kind == PointerKind.ERASER) ch.pressure else InkInputPolicy.FLAT_PRESSURE
                                if (act == InkAction.DRAW) {
                                    liveStyle = Triple(toolNow.id, colorNow, sizeNow)
                                    live.clear()
                                } else editor.beginErase()
                                point(ch.position, pressure, force = true)
                                ch.consume()
                                break
                            }
                        } else {
                            val ch = ev.changes.firstOrNull { it.id == a }
                            if (ch == null) { finish(); continue }
                            val stylus = ch.type == PointerType.Stylus || ch.type == PointerType.Eraser
                            val pressure = if (stylus) ch.pressure else InkInputPolicy.FLAT_PRESSURE
                            for (h in ch.historical) point(h.position, pressure)
                            point(ch.position, pressure)
                            ch.consume()
                            if (!ch.pressed) finish()
                        }
                    }
                }
            },
    ) {
        drawRect(Color(InkPalette.argb(InkDoc.PAPER) ?: -1))
        drawImage(layer)
        liveRev.let { }
        if (live.size >= 3) {
            val (t, col, sz) = liveStyle
            drawInkStroke(InkStroke(t, col, sz, live.toList()), scale)
        }
    }
}

private const val ERASER_RADIUS = 12f

@Composable
private fun ToolChip(icon: ImageVector, label: String, selected: Boolean, onClick: () -> Unit) {
    val c = BrainTheme.colors
    Box(
        Modifier.size(42.dp).clip(CircleShape).background(if (selected) c.t1 else c.s2)
            .clickable(role = Role.Button, onClick = onClick)
            .semantics { contentDescription = label; this.selected = selected },
        contentAlignment = Alignment.Center,
    ) { Icon(icon, null, tint = if (selected) c.bg else c.t1, modifier = Modifier.size(20.dp)) }
}

@Composable
private fun ColorDot(hex: String, selected: Boolean, label: String, onClick: () -> Unit) {
    val c = BrainTheme.colors
    val color = Color(InkPalette.argb(hex) ?: 0xFF000000.toInt())
    Box(
        Modifier.size(34.dp).clip(CircleShape).border(if (selected) 2.dp else 1.dp, if (selected) c.t1 else c.line2, CircleShape)
            .clickable(role = Role.Button, onClick = onClick).semantics { contentDescription = label; this.selected = selected },
        contentAlignment = Alignment.Center,
    ) { Box(Modifier.size(24.dp).clip(CircleShape).background(color)) }
}

@Composable
private fun SizeDot(index: Int, selected: Boolean, label: String, onClick: () -> Unit) {
    val c = BrainTheme.colors
    Box(
        Modifier.size(34.dp).clip(CircleShape).background(if (selected) c.s3 else Color.Transparent)
            .clickable(role = Role.Button, onClick = onClick).semantics { contentDescription = label; this.selected = selected },
        contentAlignment = Alignment.Center,
    ) { Box(Modifier.size((6 + index * 5).dp).clip(CircleShape).background(c.t1)) }
}

@Composable
private fun Divider() {
    Box(Modifier.width(1.dp).height(26.dp).background(BrainTheme.colors.line2))
}

/** An eraser (no such icon in the Material set): a tilted block with its band and the line it leaves. */
internal val EraserIcon: ImageVector by lazy {
    ImageVector.Builder("Eraser", 24.dp, 24.dp, 24f, 24f).apply {
        path(stroke = SolidColor(Color.Black), strokeLineWidth = 2f, strokeLineCap = StrokeCap.Round, strokeLineJoin = StrokeJoin.Round) {
            moveTo(8f, 20f); lineTo(3.5f, 15.5f); lineTo(14f, 5f); lineTo(20f, 11f); lineTo(11f, 20f); close()
            moveTo(8.5f, 10.5f); lineTo(14.5f, 16.5f)
            moveTo(13f, 20f); lineTo(21f, 20f)
        }
    }.build()
}
