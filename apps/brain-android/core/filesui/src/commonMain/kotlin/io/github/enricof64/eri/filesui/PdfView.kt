// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import androidx.compose.foundation.Image
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.filesui.resources.*
import org.jetbrains.compose.resources.stringResource

/**
 * A PDF engine behind an interface, so the platform renderer of S1 (Android `PdfRenderer`) can give way to PDFium or MuPDF
 * after the comparison (docs/dev/eri-files-pdf-engines.md) without touching a screen. An engine opens a LOCAL file.
 */
interface PdfEngine {
    /** Null when the file cannot be read as a PDF (damaged, encrypted): the screen then shows the details card. */
    fun open(path: String): PdfDocument?
}

interface PdfDocument {
    val pageCount: Int
    /** Page [index] drawn [widthPx] wide (height follows the page ratio). Safe to call from one coroutine at a time per document. */
    suspend fun render(index: Int, widthPx: Int): ImageBitmap
    fun close()
}

/** The pages of a PDF in one scrolling column (reading, no annotation yet: see the plan, "PDF in two levels"). */
@Composable
fun PdfPagesView(engine: PdfEngine, path: String, modifier: Modifier = Modifier) {
    val doc = remember(path) { engine.open(path) }
    DisposableEffect(doc) { onDispose { doc?.close() } }
    if (doc == null) { Text(stringResource(Res.string.preview_cannot), modifier.padding(24.dp)); return }
    BoxWithConstraints(modifier) {
        val widthPx = with(LocalDensity.current) { maxWidth.roundToPx() }.coerceAtLeast(1)
        LazyColumn(Modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            items(doc.pageCount) { i ->
                val bmp by produceState<ImageBitmap?>(null, doc, i, widthPx) { value = runCatching { doc.render(i, widthPx) }.getOrNull() }
                bmp?.let { Image(it, null, Modifier.fillMaxWidth(), contentScale = ContentScale.FillWidth) }
                Text(stringResource(Res.string.pdf_page, i + 1, doc.pageCount), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(horizontal = 16.dp))
            }
        }
    }
}
