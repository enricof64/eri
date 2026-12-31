// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui.scan

import androidx.compose.foundation.shape.RoundedCornerShape
import io.github.enricof64.eri.ui.theme.Radii
import io.github.enricof64.eri.ui.components.BrainTopBar
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import android.graphics.Bitmap
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.detectDragGestures
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.horizontalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.automirrored.rounded.ArrowForward
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.Delete
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material.icons.rounded.Check
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.rounded.KeyboardArrowDown
import androidx.compose.material.icons.rounded.KeyboardArrowLeft
import androidx.compose.material.icons.rounded.KeyboardArrowRight
import androidx.compose.material.icons.rounded.KeyboardArrowUp
import androidx.compose.material3.IconButton
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.FilterQuality
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.IntOffset
import io.github.enricof64.eri.filesui.resources.docscan_corner_bl
import io.github.enricof64.eri.filesui.resources.docscan_corner_br
import io.github.enricof64.eri.filesui.resources.docscan_corner_tl
import io.github.enricof64.eri.filesui.resources.docscan_corner_tr
import io.github.enricof64.eri.filesui.resources.docscan_crop_a11y
import io.github.enricof64.eri.filesui.resources.docscan_fine_hide
import io.github.enricof64.eri.filesui.resources.docscan_fine_show
import io.github.enricof64.eri.filesui.resources.docscan_loupe
import io.github.enricof64.eri.filesui.resources.docscan_nudge_down
import io.github.enricof64.eri.filesui.resources.docscan_nudge_left
import io.github.enricof64.eri.filesui.resources.docscan_nudge_right
import io.github.enricof64.eri.filesui.resources.docscan_nudge_up
import io.github.enricof64.eri.filesui.resources.docscan_step_coarse
import io.github.enricof64.eri.filesui.resources.docscan_step_fine
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.unit.IntSize
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.filesui.resources.Res
import io.github.enricof64.eri.filesui.resources.docscan_add
import io.github.enricof64.eri.filesui.resources.docscan_auto_edges
import io.github.enricof64.eri.filesui.resources.docscan_delete
import io.github.enricof64.eri.filesui.resources.docscan_done
import io.github.enricof64.eri.filesui.resources.docscan_earlier
import io.github.enricof64.eri.filesui.resources.docscan_filter_auto
import io.github.enricof64.eri.filesui.resources.docscan_filter_bw
import io.github.enricof64.eri.filesui.resources.docscan_check_corners
import io.github.enricof64.eri.filesui.resources.docscan_filter_enhanced
import io.github.enricof64.eri.filesui.resources.docscan_filter_gray
import io.github.enricof64.eri.filesui.resources.docscan_filter_original
import io.github.enricof64.eri.filesui.resources.docscan_later
import io.github.enricof64.eri.filesui.resources.docscan_page_n
import io.github.enricof64.eri.filesui.resources.docscan_retake
import io.github.enricof64.eri.filesui.resources.docscan_rotate
import io.github.enricof64.eri.filesui.resources.docscan_tab_crop
import io.github.enricof64.eri.filesui.resources.docscan_tab_look
import io.github.enricof64.eri.filesui.resources.docscan_thumb
import io.github.enricof64.eri.filesui.resources.docscan_whole
import io.github.enricof64.eri.filesui.resources.docscan_close
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.jetbrains.compose.resources.stringResource
import kotlin.math.min

private const val CROP_VIEW_SIDE = 1100
private const val LOOK_VIEW_SIDE = 1100

/**
 * Per-page editing: a strip of pages, the page itself (draggable corners on the photo, or the finished look), and the actions
 * (rotate, move earlier or later, retake, delete, add a page, find edges again, filters). Every change goes up through
 * [onSession]; the heavy work (decoding, straightening, filtering) runs off the main thread on a bounded-size copy.
 */
@Composable
internal fun ScanEditorScreen(
    store: ScanStore,
    session: ScanSession,
    selected: Int,
    onSelect: (Int) -> Unit,
    onSession: (ScanSession) -> Unit,
    onAdd: () -> Unit,
    onRetake: (Int) -> Unit,
    onDone: () -> Unit,
    onClose: () -> Unit,
) {
    val scope = androidx.compose.runtime.rememberCoroutineScope()
    var look by rememberSaveable { mutableStateOf(false) }
    val i = selected.coerceIn(0, (session.pages.size - 1).coerceAtLeast(0))
    val page = session.pages.getOrNull(i)
    Column(Modifier.fillMaxSize().background(BrainTheme.colors.bg)) {
        BrainTopBar(
            stringResource(Res.string.docscan_page_n, i + 1, session.pages.size), onBack = onClose, backLabel = stringResource(Res.string.docscan_close),
            actions = { Button(onDone, enabled = page != null) { Icon(Icons.Rounded.Check, null); Text(stringResource(Res.string.docscan_done)) } },
        )
        Row(Modifier.padding(horizontal = 12.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            FilterChip(!look, { look = false }, { Text(stringResource(Res.string.docscan_tab_crop)) })
            FilterChip(look, { look = true }, { Text(stringResource(Res.string.docscan_tab_look)) })
        }
        Box(Modifier.weight(1f).fillMaxWidth().padding(8.dp), contentAlignment = Alignment.Center) {
            if (page != null) {
                if (!look) CropPane(store, page, { session.replace(i, it.copy(needsCheck = false)).let(onSession) }) else LookPane(store, page)
            }
        }
        if (page != null) {
            if (!look) {
                if (page.needsCheck) Text(stringResource(Res.string.docscan_check_corners), color = MaterialTheme.colorScheme.error, style = BrainType.bodySmall, modifier = Modifier.padding(horizontal = 12.dp))
                Row(Modifier.fillMaxWidth().padding(horizontal = 12.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    TextButton({
                        scope.launch {
                            val d = withContext(Dispatchers.IO) { ScanBitmaps.detectPage(store.file(page).absolutePath) }
                            onSession(session.replace(i, page.copy(quad = rotateTo(d.quad, page.quarterTurns), needsCheck = d.needsCheck)))
                        }
                    }) { Text(stringResource(Res.string.docscan_auto_edges)) }
                    TextButton({ onSession(session.replace(i, page.copy(quad = Quad.fullFrame(), needsCheck = false))) }) { Text(stringResource(Res.string.docscan_whole)) }
                }
            } else {
                Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).padding(horizontal = 12.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    for ((f, label) in listOf(
                        ScanFilter.ORIGINAL to Res.string.docscan_filter_original, ScanFilter.ENHANCED to Res.string.docscan_filter_enhanced,
                        ScanFilter.GRAYSCALE to Res.string.docscan_filter_gray, ScanFilter.BLACK_WHITE to Res.string.docscan_filter_bw,
                        ScanFilter.AUTO to Res.string.docscan_filter_auto)) {
                        FilterChip(page.filter == f, { onSession(session.replace(i, page.copy(filter = f))) }, { Text(stringResource(label)) })
                    }
                }
            }
            Row(Modifier.fillMaxWidth().padding(vertical = 4.dp), horizontalArrangement = Arrangement.SpaceEvenly) {
                Act(Icons.Rounded.Refresh, stringResource(Res.string.docscan_rotate)) { onSession(session.replace(i, page.turnedCw())) }
                Act(Icons.AutoMirrored.Rounded.ArrowBack, stringResource(Res.string.docscan_earlier), i > 0) { onSession(session.move(i, -1)); onSelect(i - 1) }
                Act(Icons.AutoMirrored.Rounded.ArrowForward, stringResource(Res.string.docscan_later), i < session.pages.lastIndex) { onSession(session.move(i, 1)); onSelect(i + 1) }
                Act(Icons.Rounded.Refresh, stringResource(Res.string.docscan_retake)) { onRetake(i) }
                Act(Icons.Rounded.Delete, stringResource(Res.string.docscan_delete)) { onSession(session.remove(i)); onSelect((i - 1).coerceAtLeast(0)) }
            }
        }
        LazyRow(Modifier.fillMaxWidth().padding(8.dp), horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
            itemsIndexed(session.pages, key = { _, p -> p.file }) { n, p ->
                val thumb by produceState<Bitmap?>(null, p.file, p.quarterTurns) { value = withContext(Dispatchers.IO) { ScanBitmaps.loadUpright(store.file(p).absolutePath, p.quarterTurns, 160) } }
                val label = stringResource(Res.string.docscan_thumb, n + 1)
                Box(Modifier.size(width = 56.dp, height = 72.dp).clip(RoundedCornerShape(Radii.thumb)).border(if (n == i) 3.dp else 1.dp, if (n == i) BrainTheme.colors.t1 else BrainTheme.colors.line2, RoundedCornerShape(Radii.thumb)).clickable(onClickLabel = label) { onSelect(n) }) {
                    thumb?.let { Image(it.asImageBitmap(), label, Modifier.fillMaxSize(), contentScale = ContentScale.Crop) }
                }
            }
            item {
                Box(Modifier.size(width = 56.dp, height = 72.dp).clip(RoundedCornerShape(Radii.thumb)).border(1.dp, BrainTheme.colors.line2, RoundedCornerShape(Radii.thumb)).clickable(onClickLabel = stringResource(Res.string.docscan_add)) { onAdd() }, contentAlignment = Alignment.Center) {
                    Icon(Icons.Rounded.Add, stringResource(Res.string.docscan_add))
                }
            }
        }
    }
}

/** A re-detected quad is in the photo's own frame; the page may have been turned since, so turn the quad the same way. */
private fun rotateTo(q: Quad, turns: Int): Quad { var r = q; repeat(((turns % 4) + 4) % 4) { r = r.rotatedCw() }; return r }

@Composable
private fun Act(icon: ImageVector, label: String, enabled: Boolean = true, onClick: () -> Unit) {
    Column(
        Modifier.width(64.dp).clickable(enabled = enabled, onClickLabel = label, onClick = onClick).padding(vertical = 6.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Icon(icon, null, tint = if (enabled) BrainTheme.colors.t1 else BrainTheme.colors.t3)
        Text(label, style = BrainType.label, color = if (enabled) BrainTheme.colors.t1 else BrainTheme.colors.t3, maxLines = 1)
    }
}

/** The finished page: straightened and filtered, rendered off the main thread. */
@Composable
private fun LookPane(store: ScanStore, page: ScanPage) {
    val bmp by produceState<Bitmap?>(null, page) { value = withContext(Dispatchers.IO) { ScanBitmaps.render(store.file(page), page, LOOK_VIEW_SIDE) } }
    val b = bmp
    if (b == null) CircularProgressIndicator() else Image(b.asImageBitmap(), null, Modifier.fillMaxSize(), contentScale = ContentScale.Fit)
}

/**
 * The photo with four draggable corner handles. The quad is committed to [onChange] when the finger lifts (and only if it stays convex).
 * While a corner is dragged a magnifier (the loupe) shows that spot three times larger, parked away from the finger. Under the photo a
 * "Fine adjust" panel picks a corner and nudges it by 1 or 10 photo pixels with arrow buttons: the way to place a corner exactly, and
 * the way for a person who uses a screen reader (a drag cannot be done from TalkBack).
 */
@Composable
private fun CropPane(store: ScanStore, page: ScanPage, onChange: (ScanPage) -> Unit) {
    val bmp by produceState<Bitmap?>(null, page.file, page.quarterTurns) { value = withContext(Dispatchers.IO) { ScanBitmaps.loadUpright(store.file(page).absolutePath, page.quarterTurns, CROP_VIEW_SIDE) } }
    val photo by produceState<IntSize?>(null, page.file, page.quarterTurns) { value = withContext(Dispatchers.IO) { ScanBitmaps.photoSize(store.file(page).absolutePath, page.quarterTurns) } }
    val b = bmp ?: run { CircularProgressIndicator(); return }
    var live by remember(page.file, page.quad) { mutableStateOf(page.quad) }
    var box by remember { mutableStateOf(IntSize.Zero) }
    var dragging by remember { mutableStateOf(-1) }
    var sel by rememberSaveable(page.file) { mutableStateOf(0) }
    var fine by rememberSaveable { mutableStateOf(false) }
    var coarse by rememberSaveable { mutableStateOf(false) }
    val pageNow by rememberUpdatedState(page)
    val ok = MaterialTheme.colorScheme.primary
    val bad = MaterialTheme.colorScheme.error
    val a11y = stringResource(Res.string.docscan_crop_a11y)
    fun nudge(dir: CornerAdjust.Dir) {
        val ps = photo ?: return
        val q = CornerAdjust.nudged(live, sel, dir, if (coarse) CornerAdjust.COARSE_PX else CornerAdjust.FINE_PX, ps.width, ps.height)
        if (q != live) { live = q; onChange(pageNow.copy(quad = q)) }
    }
    Column(Modifier.fillMaxSize()) {
        Box(Modifier.weight(1f).fillMaxWidth().onSizeChanged { box = it }.semantics { contentDescription = a11y }) {
            Image(b.asImageBitmap(), null, Modifier.fillMaxSize(), contentScale = ContentScale.Fit)
            // where the fitted photo sits inside the box
            val scale = if (box.width == 0) 1f else min(box.width.toFloat() / b.width, box.height.toFloat() / b.height)
            val dw = b.width * scale; val dh = b.height * scale
            val ox = (box.width - dw) / 2f; val oy = (box.height - dh) / 2f
            Canvas(
                Modifier.fillMaxSize().pointerInput(page.file, page.quarterTurns, box) {
                    var idx = -1
                    detectDragGestures(
                        onDragStart = { at ->
                            val pts = live.points.map { Offset(ox + (it.x * dw).toFloat(), oy + (it.y * dh).toFloat()) }
                            val d = pts.mapIndexed { n, p -> n to (p - at).getDistance() }.minByOrNull { it.second }
                            idx = if (d != null && d.second < 56.dp.toPx()) d.first else -1
                            dragging = idx
                            if (idx >= 0) sel = idx
                        },
                        onDrag = { change, delta ->
                            if (idx >= 0) {
                                change.consume()
                                val p = live.points[idx]
                                live = live.with(idx, Pt((p.x + delta.x / dw).coerceIn(0.0, 1.0), (p.y + delta.y / dh).coerceIn(0.0, 1.0)))
                            }
                        },
                        onDragEnd = { if (idx >= 0 && live.isConvex()) onChange(pageNow.copy(quad = live)) else live = pageNow.quad; idx = -1; dragging = -1 },
                        onDragCancel = { live = pageNow.quad; idx = -1; dragging = -1 },
                    )
                },
            ) {
                val pts = live.points.map { Offset(ox + (it.x * dw).toFloat(), oy + (it.y * dh).toFloat()) }
                val col = if (live.isConvex()) ok else bad
                val path = Path().apply { moveTo(pts[0].x, pts[0].y); for (k in 1..3) lineTo(pts[k].x, pts[k].y); close() }
                drawPath(path, col.copy(alpha = 0.15f))
                drawPath(path, col, style = Stroke(width = 3.dp.toPx()))
                for ((n, p) in pts.withIndex()) {
                    if (fine && n == sel) drawCircle(col, 20.dp.toPx(), p, style = Stroke(width = 2.dp.toPx()))
                    drawCircle(Color.White, 14.dp.toPx(), p); drawCircle(col, 11.dp.toPx(), p)
                }
            }
            // the loupe: while a corner is dragged, or while the fine-adjust panel is open for the selected corner
            val watched = if (dragging >= 0) dragging else if (fine) sel else -1
            if (watched >= 0 && box.width > 0) {
                val c = live.points[watched]
                Loupe(b.asImageBitmap(), c, scale, Modifier.align(if (CornerAdjust.loupeAtBottom(c.y)) Alignment.BottomCenter else Alignment.TopCenter).padding(8.dp))
            }
        }
        TextButton({ fine = !fine }, Modifier.align(Alignment.CenterHorizontally)) {
            Text(stringResource(if (fine) Res.string.docscan_fine_hide else Res.string.docscan_fine_show))
        }
        if (fine) {
            Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                // a chip announces its own "selected" state; the label says WHERE the corner is, which a screen reader user cannot see
                for ((n, label) in listOf(Res.string.docscan_corner_tl, Res.string.docscan_corner_tr, Res.string.docscan_corner_br, Res.string.docscan_corner_bl).withIndex()) {
                    FilterChip(sel == n, { sel = n }, { Text(stringResource(label)) })
                }
            }
            Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                FilterChip(coarse, { coarse = !coarse }, { Text(stringResource(if (coarse) Res.string.docscan_step_coarse else Res.string.docscan_step_fine)) })
                Arrow(Icons.Rounded.KeyboardArrowLeft, stringResource(Res.string.docscan_nudge_left)) { nudge(CornerAdjust.Dir.LEFT) }
                Arrow(Icons.Rounded.KeyboardArrowUp, stringResource(Res.string.docscan_nudge_up)) { nudge(CornerAdjust.Dir.UP) }
                Arrow(Icons.Rounded.KeyboardArrowDown, stringResource(Res.string.docscan_nudge_down)) { nudge(CornerAdjust.Dir.DOWN) }
                Arrow(Icons.Rounded.KeyboardArrowRight, stringResource(Res.string.docscan_nudge_right)) { nudge(CornerAdjust.Dir.RIGHT) }
            }
        }
    }
}

@Composable
private fun Arrow(icon: ImageVector, label: String, onClick: () -> Unit) {
    IconButton(onClick) { Icon(icon, label) }
}

private val LOUPE_SIZE = 120.dp

/**
 * The magnifier: a round window on the photo around [corner] (fractions), [CornerAdjust.ZOOM] times larger than the editor shows it,
 * with a crosshair on the corner. [scale] is how many screen pixels one pixel of [image] takes in the editor. It draws the
 * photo's own pixels (no copy is made), and is announced by screen readers as a magnified view.
 */
@Composable
private fun Loupe(image: ImageBitmap, corner: Pt, scale: Float, modifier: Modifier = Modifier) {
    val label = stringResource(Res.string.docscan_loupe)
    val density = LocalDensity.current
    val px = with(density) { LOUPE_SIZE.roundToPx() }
    val side = (px / (CornerAdjust.ZOOM * scale)).toInt().coerceAtLeast(8)
    val w = CornerAdjust.window(corner, image.width, image.height, side) ?: return
    val line = MaterialTheme.colorScheme.primary
    Canvas(modifier.size(LOUPE_SIZE).clip(CircleShape).background(Color.Black).border(3.dp, Color.White, CircleShape).semantics { contentDescription = label }) {
        drawImage(image, srcOffset = IntOffset(w.left, w.top), srcSize = IntSize(w.side, w.side), dstSize = IntSize(size.width.toInt(), size.height.toInt()), filterQuality = FilterQuality.Medium)
        val c = Offset(w.crossX * size.width, w.crossY * size.height)
        val arm = 14.dp.toPx()
        drawLine(Color.Black, Offset(c.x - arm, c.y), Offset(c.x + arm, c.y), strokeWidth = 4.dp.toPx())
        drawLine(Color.Black, Offset(c.x, c.y - arm), Offset(c.x, c.y + arm), strokeWidth = 4.dp.toPx())
        drawLine(line, Offset(c.x - arm, c.y), Offset(c.x + arm, c.y), strokeWidth = 2.dp.toPx())
        drawLine(line, Offset(c.x, c.y - arm), Offset(c.x, c.y + arm), strokeWidth = 2.dp.toPx())
    }
}
