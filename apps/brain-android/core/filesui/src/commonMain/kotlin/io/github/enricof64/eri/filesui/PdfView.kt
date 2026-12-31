// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import androidx.compose.foundation.Image
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.gestures.calculateZoom
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.AssistChip
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateMapOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.input.pointer.PointerEventPass
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.filesui.resources.*
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import org.jetbrains.compose.resources.stringResource

/**
 * A PDF engine behind an interface, so the platform renderer of S1 (Android `PdfRenderer`) can give way to PDFium or MuPDF
 * after the comparison (docs/dev/eri-files-pdf-engines.md) without touching a screen. An engine opens a LOCAL file and never
 * touches the network: the pages come from the copy on the phone, which is why a pinned file reads offline.
 */
interface PdfEngine {
    /** [PdfOpenResult.Failed] when the file cannot be read as a PDF (damaged, password): the screen then shows the details card. */
    fun open(path: String): PdfOpenResult
}

interface PdfDocument {
    val pageCount: Int
    /**
     * Page [index] drawn [widthPx] wide (height follows the page ratio). Calls may overlap: the engine serialises them. After
     * [close] a call fails (it never crashes the process).
     */
    suspend fun render(index: Int, widthPx: Int): ImageBitmap
    /** Whether [search] works: only an engine with a text layer (PDFKit on iOS). The search button is not offered otherwise. */
    val canSearch: Boolean get() = false
    /**
     * The 0-based page of each match of [query], in reading order (a page with three matches appears three times), at most [limit].
     * Empty when nothing matches or the engine cannot search. Serialised with [render] by the engine.
     */
    suspend fun search(query: String, limit: Int = PdfSearch.MAX_HITS): List<Int> = emptyList()
    /** Safe at any time, also while a page is being drawn: the document closes when that page is done. */
    fun close()
}

/**
 * The pages of a PDF in one scrolling column: pinch (or double tap) to zoom, a "go to page" field, pages drawn only when they come
 * into view and kept in a byte-budgeted LRU (see [PageCache]). Reading only: no annotation yet (see the plan, "PDF in two levels").
 */
@Composable
fun PdfPagesView(engine: PdfEngine, path: String, modifier: Modifier = Modifier) {
    val opened = remember(path) { engine.openChecked(path) }
    DisposableEffect(opened) { onDispose { (opened as? PdfOpenResult.Opened)?.doc?.close() } }
    when (opened) {
        is PdfOpenResult.Failed -> Text(stringResource(Res.string.preview_cannot), modifier.padding(24.dp))
        is PdfOpenResult.Opened -> PdfPages(opened.doc, modifier)
    }
}

private const val CACHE_BYTES = 96L * 1024 * 1024

@Composable
private fun PdfPages(doc: PdfDocument, modifier: Modifier) {
    val listState = rememberLazyListState()
    val hScroll = rememberScrollState()
    val scope = rememberCoroutineScope()
    var zoom by remember(doc) { mutableFloatStateOf(PdfZoom.MIN) }
    val cache = remember(doc) { PageCache<ImageBitmap>(CACHE_BYTES) { it.width.toLong() * it.height * 4 } }
    val ratios = remember(doc) { mutableStateMapOf<Int, Float>() }
    var lastRatio by remember(doc) { mutableFloatStateOf(1.414f) }
    var asking by remember { mutableStateOf(false) }
    var searching by remember(doc) { mutableStateOf(false) }
    val current by remember(doc) { derivedStateOf { PageJump.current(listState.firstVisibleItemIndex, doc.pageCount) } }

    BoxWithConstraints(modifier.fillMaxSize()) {
        val viewportDp = maxWidth
        val viewportPx = with(LocalDensity.current) { viewportDp.roundToPx() }.coerceAtLeast(1)
        Box(
            Modifier.fillMaxSize()
                // two fingers zoom; one finger is left to the list and the pager. Seen on the way DOWN, so the list does not also scroll.
                .pointerInput(doc) {
                    awaitEachGesture {
                        awaitFirstDown(requireUnconsumed = false, pass = PointerEventPass.Initial)
                        do {
                            val ev = awaitPointerEvent(PointerEventPass.Initial)
                            if (ev.changes.count { it.pressed } >= 2) {
                                val z = ev.calculateZoom()
                                if (z != 1f) { zoom = PdfZoom.clamp(zoom * z); ev.changes.forEach { it.consume() } }
                            }
                        } while (ev.changes.any { it.pressed })
                    }
                }
                .pointerInput(doc) { detectTapGestures(onDoubleTap = { zoom = PdfZoom.doubleTap(zoom) }) },
        ) {
            Box(Modifier.fillMaxSize().horizontalScroll(hScroll)) {
                LazyColumn(
                    Modifier.width(viewportDp * zoom).fillMaxHeight(), state = listState,
                    verticalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    items(doc.pageCount, key = { it }) { i ->
                        PdfPage(doc, i, viewportPx, zoom, cache, ratios[i] ?: lastRatio) { lastRatio = it; ratios[i] = it }
                    }
                }
            }
            AssistChip(
                onClick = { asking = true },
                label = { Text(stringResource(Res.string.pdf_page, current, doc.pageCount)) },
                modifier = Modifier.align(Alignment.BottomCenter).padding(12.dp),
            )
            // only an engine with a text layer offers it; Android's renderer does not, so its screen is unchanged
            if (doc.canSearch) {
                if (searching) PdfSearchBar(doc, { page -> scope.launch { listState.scrollToItem(page) } }, { searching = false }, Modifier.align(Alignment.TopCenter))
                else AssistChip(
                    onClick = { searching = true },
                    label = { Text(stringResource(Res.string.pdf_search)) },
                    modifier = Modifier.align(Alignment.TopEnd).padding(12.dp),
                )
            }
        }
    }
    if (asking) PageJumpDialog(doc.pageCount, onDismiss = { asking = false }) { index ->
        asking = false
        scope.launch { listState.scrollToItem(index) }
    }
}

@Composable
private fun PdfPage(
    doc: PdfDocument, i: Int, viewportPx: Int, zoom: Float, cache: PageCache<ImageBitmap>, ratio: Float, onRatio: (Float) -> Unit,
) {
    val width = PdfZoom.renderWidth(viewportPx, zoom, ratio)
    var bmp by remember(doc, i) { mutableStateOf<ImageBitmap?>(null) }
    var failed by remember(doc, i) { mutableStateOf(false) }
    var attempt by remember(doc, i) { mutableIntStateOf(0) }
    LaunchedEffect(doc, i, width, attempt) {
        val key = PageKey(i, width)
        cache.get(key)?.let { bmp = it; return@LaunchedEffect }
        // a blurry copy already on screen: wait until the pinch settles, then draw the sharp one
        if (bmp == null) cache.nearest(i, width)?.let { bmp = it } else delay(150)
        try {
            val b = doc.render(i, width)
            cache.put(key, b)
            onRatio(b.height.toFloat() / b.width)
            bmp = b; failed = false
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            failed = true
        }
    }
    Column(Modifier.fillMaxWidth()) {
        val shown = bmp
        Box(Modifier.fillMaxWidth().aspectRatio(1f / (if (shown != null) shown.height.toFloat() / shown.width else ratio)), contentAlignment = Alignment.Center) {
            when {
                shown != null -> Image(shown, null, Modifier.fillMaxSize(), contentScale = ContentScale.FillWidth)
                failed -> Column(horizontalAlignment = Alignment.CenterHorizontally) {
                    Text(stringResource(Res.string.pdf_page_failed), color = MaterialTheme.colorScheme.onSurfaceVariant)
                    TextButton({ failed = false; attempt++ }) { Text(stringResource(Res.string.retry)) }
                }
                else -> CircularProgressIndicator()
            }
        }
        Text(
            stringResource(Res.string.pdf_page, i + 1, doc.pageCount), style = MaterialTheme.typography.labelSmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(horizontal = 16.dp),
        )
    }
}

/** The search field of a PDF with a text layer: runs on the keyboard's search key, then steps through the matches, page by page. */
@Composable
private fun PdfSearchBar(doc: PdfDocument, goTo: (Int) -> Unit, close: () -> Unit, modifier: Modifier) {
    var query by remember { mutableStateOf("") }
    var hits by remember { mutableStateOf<List<Int>?>(null) }
    var at by remember { mutableIntStateOf(-1) }
    var busy by remember { mutableStateOf(false) }
    val scope = rememberCoroutineScope()
    fun run() {
        if (busy || !PdfSearch.runnable(query)) return
        scope.launch {
            busy = true
            val found = try { doc.search(query.trim()) } catch (e: CancellationException) { throw e } catch (e: Exception) { emptyList() }
            busy = false
            hits = found
            at = PdfSearch.step(found.size, -1, true)
            if (at >= 0) goTo(found[at])
        }
    }
    fun move(forward: Boolean) {
        val h = hits ?: return
        at = PdfSearch.step(h.size, at, forward)
        if (at >= 0) goTo(h[at])
    }
    Surface(modifier.padding(8.dp), shape = MaterialTheme.shapes.medium, tonalElevation = 3.dp, shadowElevation = 2.dp) {
        Column(Modifier.padding(8.dp)) {
            OutlinedTextField(
                query, { query = it; hits = null; at = -1 }, singleLine = true, modifier = Modifier.fillMaxWidth(),
                placeholder = { Text(stringResource(Res.string.pdf_search_hint)) },
                keyboardOptions = KeyboardOptions(imeAction = ImeAction.Search),
                keyboardActions = KeyboardActions(onSearch = { run() }),
            )
            Row(verticalAlignment = Alignment.CenterVertically) {
                val h = hits
                val line = when {
                    busy || h == null -> ""
                    h.isEmpty() -> stringResource(Res.string.pdf_search_none)
                    else -> stringResource(Res.string.pdf_search_count, at + 1, h.size)
                }
                Text(line, Modifier.weight(1f).padding(horizontal = 4.dp), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                val any = !h.isNullOrEmpty()
                TextButton({ move(false) }, enabled = any) { Text(stringResource(Res.string.pdf_search_prev)) }
                TextButton({ move(true) }, enabled = any) { Text(stringResource(Res.string.pdf_search_next)) }
                TextButton(close) { Text(stringResource(Res.string.close)) }
            }
        }
    }
}

@Composable
private fun PageJumpDialog(pageCount: Int, onDismiss: () -> Unit, go: (Int) -> Unit) {
    var text by remember { mutableStateOf("") }
    val target = PageJump.parse(text, pageCount)
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(stringResource(Res.string.pdf_jump_title)) },
        text = {
            OutlinedTextField(
                text, { text = it.filter { c -> c.isDigit() }.take(6) }, singleLine = true,
                label = { Text(stringResource(Res.string.pdf_jump_hint, pageCount)) },
                isError = text.isNotEmpty() && target == null,
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number),
            )
        },
        confirmButton = { TextButton({ target?.let(go) }, enabled = target != null) { Text(stringResource(Res.string.pdf_jump_go)) } },
        dismissButton = { TextButton(onDismiss) { Text(stringResource(Res.string.close)) } },
    )
}
