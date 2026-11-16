package io.github.enricof64.eri.notes.ui

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.detectDragGestures
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.Redo
import androidx.compose.material.icons.automirrored.rounded.Undo
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.notes.ink.InkDoc
import io.github.enricof64.eri.notes.ink.InkEditor
import io.github.enricof64.eri.notes.ink.InkInputPolicy
import io.github.enricof64.eri.notes.ink.InkPalette
import io.github.enricof64.eri.notes.ink.InkStroke
import io.github.enricof64.eri.notes.ink.InkTool
import io.github.enricof64.eri.notes.ink.drawInkStroke
import io.github.enricof64.eri.notes.ink.drawInkStrokes
import io.github.enricof64.eri.notes.resources.*
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.components.BrainChip
import io.github.enricof64.eri.ui.theme.BrainTheme
import org.jetbrains.compose.resources.stringResource

/**
 * A simple sketch sheet (SPEC §266): pen, highlighter, eraser, three sizes, undo / redo, on a white sheet (1000 units wide, like
 * Android's drawing editor). The strokes are the `eri-ink` JSON Android edits too, so a drawing opens on either app.
 * Touch or Apple Pencil; one sheet height (no «more room»).
 */
@Composable
fun DrawingScreen(initial: InkDoc, saving: Boolean, onDone: (InkDoc) -> Unit, onDiscard: () -> Unit) {
    val c = BrainTheme.colors
    val editor = remember { InkEditor(initial) }
    var rev by remember { mutableIntStateOf(0) }
    var tool by remember { mutableStateOf(InkTool.PEN) }
    var colorIx by remember { mutableIntStateOf(0) }
    var sizeIx by remember { mutableIntStateOf(1) }
    var confirm by remember { mutableStateOf(false) }
    val live = remember { mutableStateListOf<Float>() }
    @Suppress("UNUSED_EXPRESSION") rev

    val palette = if (tool == InkTool.HIGHLIGHTER) InkPalette.highlighter else InkPalette.pen
    val sizes = if (tool == InkTool.HIGHLIGHTER) InkPalette.highlighterSizes else InkPalette.penSizes
    val color = palette[colorIx.coerceIn(0, palette.lastIndex)]
    val size = sizes[sizeIx.coerceIn(0, sizes.lastIndex)]

    Column(Modifier.fillMaxSize().background(c.bg).statusBarsPadding().navigationBarsPadding()) {
        Row(Modifier.fillMaxWidth().height(56.dp).padding(horizontal = 8.dp), verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(2.dp)) {
            BarIcon(stringResource(Res.string.drawing_close), true, { if (editor.changed) confirm = true else onDiscard() }) { Icon(Icons.Rounded.Close, null, tint = c.t1) }
            Text(stringResource(Res.string.drawing), color = c.t1, modifier = Modifier.weight(1f).padding(start = 8.dp))
            BarIcon(stringResource(Res.string.drawing_undo), editor.canUndo, { editor.undo(); rev++ }) { Icon(Icons.AutoMirrored.Rounded.Undo, null, tint = if (editor.canUndo) c.t1 else c.t3) }
            BarIcon(stringResource(Res.string.drawing_redo), editor.canRedo, { editor.redo(); rev++ }) { Icon(Icons.AutoMirrored.Rounded.Redo, null, tint = if (editor.canRedo) c.t1 else c.t3) }
            Box(Modifier.padding(start = 6.dp, end = 6.dp)) {
                BrainButton(stringResource(Res.string.drawing_done), onClick = { if (!saving) onDone(editor.doc()) }, height = 36.dp, enabled = !saving)
            }
        }
        BoxWithConstraints(Modifier.weight(1f).fillMaxWidth().padding(16.dp), contentAlignment = Alignment.Center) {
            val density = LocalDensity.current
            // sheet units -> dp: the whole sheet fits the area
            val unit = minOf(maxWidth.value / editor.width, maxHeight.value / editor.height)
            val pxPerUnit = unit * density.density
            val w = (editor.width * unit).dp
            val h = (editor.height * unit).dp
            Canvas(
                Modifier.size(w, h).clip(RoundedCornerShape(12.dp)).background(Color(InkPalette.argb(initial.background) ?: -1))
                    .border(1.dp, c.line, RoundedCornerShape(12.dp))
                    .pointerInput(tool, color, size) {
                        detectTapGestures { o ->
                            if (tool == InkTool.ERASER) {
                                editor.beginErase(); editor.eraseAt(o.x / pxPerUnit, o.y / pxPerUnit, 18f); editor.endErase()
                            } else editor.add(InkStroke(tool.id, color, size, listOf(o.x / pxPerUnit, o.y / pxPerUnit, InkInputPolicy.FLAT_PRESSURE)))
                            rev++
                        }
                    }
                    .pointerInput(tool, color, size) {
                        detectDragGestures(
                            onDragStart = { o: Offset ->
                                live.clear()
                                if (tool == InkTool.ERASER) { editor.beginErase(); editor.eraseAt(o.x / pxPerUnit, o.y / pxPerUnit, 18f); rev++ }
                                else live.addAll(listOf(o.x / pxPerUnit, o.y / pxPerUnit, InkInputPolicy.FLAT_PRESSURE))
                            },
                            onDrag = { change, _ ->
                                val x = change.position.x / pxPerUnit
                                val y = change.position.y / pxPerUnit
                                if (tool == InkTool.ERASER) { if (editor.eraseAt(x, y, 18f)) rev++ }
                                else live.addAll(listOf(x, y, if (change.pressure > 0f && change.pressure != 1f) change.pressure else InkInputPolicy.FLAT_PRESSURE))
                            },
                            onDragEnd = { finish(editor, tool, color, size, live) { rev++ } },
                            onDragCancel = { finish(editor, tool, color, size, live) { rev++ } },
                        )
                    },
            ) {
                @Suppress("UNUSED_EXPRESSION") rev
                drawInkStrokes(editor.strokes, pxPerUnit)
                if (live.size >= 3) drawInkStroke(InkStroke(tool.id, color, size, live.toList()), pxPerUnit)
            }
        }
        Column(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 10.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
            Row(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalAlignment = Alignment.CenterVertically) {
                BrainChip(stringResource(Res.string.drawing_pen), tool == InkTool.PEN, { tool = InkTool.PEN; colorIx = 0 })
                BrainChip(stringResource(Res.string.drawing_highlighter), tool == InkTool.HIGHLIGHTER, { tool = InkTool.HIGHLIGHTER; colorIx = 0; sizeIx = 1 })
                BrainChip(stringResource(Res.string.drawing_eraser), tool == InkTool.ERASER, { tool = InkTool.ERASER })
            }
            if (tool != InkTool.ERASER) {
                Row(horizontalArrangement = Arrangement.spacedBy(12.dp), verticalAlignment = Alignment.CenterVertically) {
                    palette.forEachIndexed { i, hex ->
                        val sel = i == colorIx
                        Box(
                            Modifier.size(32.dp).clip(CircleShape).background(Color(InkPalette.argb(hex) ?: 0))
                                .border(if (sel) 3.dp else 1.dp, if (sel) c.t1 else c.line2, CircleShape)
                                .clickable(role = Role.Button) { colorIx = i },
                        )
                    }
                    Box(Modifier.weight(1f))
                    sizes.forEachIndexed { i, _ ->
                        val sel = i == sizeIx
                        Box(Modifier.size(32.dp).clip(CircleShape).background(if (sel) c.s2 else Color.Transparent).clickable(role = Role.Button) { sizeIx = i },
                            contentAlignment = Alignment.Center) {
                            Box(Modifier.size((6 + i * 5).dp).clip(CircleShape).background(c.t1))
                        }
                    }
                }
            }
        }
    }
    if (confirm) {
        AlertDialog(
            onDismissRequest = { confirm = false },
            containerColor = c.s1,
            title = { Text(stringResource(Res.string.drawing_discard_title)) },
            text = { Text(stringResource(Res.string.drawing_discard_text)) },
            confirmButton = { TextButton(onClick = { confirm = false; onDiscard() }) { Text(stringResource(Res.string.drawing_discard), color = c.rose) } },
            dismissButton = { TextButton(onClick = { confirm = false }) { Text(stringResource(Res.string.cancel), color = c.t2) } },
        )
    }
}

private fun finish(editor: InkEditor, tool: InkTool, color: String, size: Float, live: MutableList<Float>, changed: () -> Unit) {
    if (tool == InkTool.ERASER) editor.endErase()
    else if (live.size >= 3) editor.add(InkStroke(tool.id, color, size, live.toList()))
    live.clear()
    changed()
}

@Composable
private fun BarIcon(label: String, enabled: Boolean, onClick: () -> Unit, icon: @Composable () -> Unit) {
    Box(Modifier.size(44.dp).clip(CircleShape).clickable(enabled = enabled, role = Role.Button, onClick = onClick).semantics { contentDescription = label }, contentAlignment = Alignment.Center) {
        Box(Modifier.size(22.dp)) { icon() }
    }
}
