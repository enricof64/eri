// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.ui

import android.content.ClipData
import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.Color
import android.graphics.pdf.PdfRenderer
import android.os.ParcelFileDescriptor
import androidx.compose.foundation.Image
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.KeyboardArrowLeft
import androidx.compose.material.icons.automirrored.rounded.KeyboardArrowRight
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.produceState
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.core.content.FileProvider
import androidx.core.graphics.createBitmap
import io.github.enricof64.eri.chat.R
import io.github.enricof64.eri.chat.conversation.PdfView
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.io.File
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.chatui.resources.*

/**
 * SPEC §156: the original PDF of a cited document, in the app, opened at the
 * page of the passage (android.graphics.pdf.PdfRenderer: no extra library),
 * with previous/next and «Apri con…» for an external viewer. The quote stays
 * highlighted in the text preview underneath; the page image has no highlight.
 */
@Composable
fun PdfViewerDialog(v: PdfView, onDismiss: () -> Unit) {
    val context = LocalContext.current
    var file by remember(v.bytes) { mutableStateOf<File?>(null) }
    var doc by remember(v.bytes) { mutableStateOf<PdfDoc?>(null) }
    var failed by remember(v.bytes) { mutableStateOf(false) }
    var index by remember(v.bytes) { mutableIntStateOf(0) }
    var bitmap by remember(v.bytes) { mutableStateOf<Bitmap?>(null) }
    val widthPx = with(LocalDensity.current) { LocalConfiguration.current.screenWidthDp.dp.roundToPx() }

    LaunchedEffect(v.bytes) {
        val bytes = v.bytes ?: return@LaunchedEffect
        val opened = withContext(Dispatchers.IO) { runCatching { PdfDoc.open(cacheCopy(context, bytes)) }.getOrNull() }
        if (opened == null) { failed = true; return@LaunchedEffect }
        file = opened.file
        doc = opened
        index = v.startIndex(opened.pageCount)
    }
    DisposableEffect(doc) {
        val d = doc
        onDispose { d?.close() }
    }
    LaunchedEffect(doc, index, widthPx) {
        val d = doc ?: return@LaunchedEffect
        bitmap = withContext(Dispatchers.IO) { runCatching { d.render(index, widthPx) }.getOrNull() }
        if (bitmap == null) failed = true
    }

    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(v.title, maxLines = 2, overflow = TextOverflow.Ellipsis) },
        text = {
            Column(Modifier.heightIn(max = 560.dp).verticalScroll(rememberScrollState()),
                horizontalAlignment = Alignment.CenterHorizontally) {
                val d = doc
                val b = bitmap
                when {
                    failed -> Text(stringResource(Res.string.pdf_unreadable), style = MaterialTheme.typography.bodyMedium)
                    v.loading || d == null || b == null -> CircularProgressIndicator(Modifier.padding(Space.lg))
                    else -> {
                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween,
                            verticalAlignment = Alignment.CenterVertically) {
                            IconButton(onClick = { index -= 1 }, enabled = index > 0) {
                                Icon(Icons.AutoMirrored.Rounded.KeyboardArrowLeft, stringResource(Res.string.pdf_prev))
                            }
                            Text(stringResource(Res.string.pdf_page_of, index + 1, d.pageCount),
                                style = MaterialTheme.typography.labelMedium)
                            IconButton(onClick = { index += 1 }, enabled = index < d.pageCount - 1) {
                                Icon(Icons.AutoMirrored.Rounded.KeyboardArrowRight, stringResource(Res.string.pdf_next))
                            }
                        }
                        Image(b.asImageBitmap(), contentDescription = stringResource(Res.string.pdf_page_of, index + 1, d.pageCount),
                            contentScale = ContentScale.FillWidth, modifier = Modifier.fillMaxWidth())
                    }
                }
            }
        },
        confirmButton = {
            file?.let { f ->
                TextButton(onClick = { openWith(context, f, v.title, index + 1) }) { Text(stringResource(Res.string.pdf_open_with)) }
            }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text(stringResource(Res.string.pf_close)) } },
    )
}

/** An open PdfRenderer over a cached file; [close] releases both. */
private class PdfDoc(val file: File, private val fd: ParcelFileDescriptor, private val renderer: PdfRenderer) {
    val pageCount: Int get() = renderer.pageCount

    /** One page at [widthPx] (capped: a poster-sized page must not allocate hundreds of MB). */
    @Synchronized
    fun render(index: Int, widthPx: Int): Bitmap = renderer.openPage(index).use { page ->
        val w = widthPx.coerceIn(320, 2048)
        val h = (w.toFloat() * page.height / page.width.coerceAtLeast(1)).toInt().coerceIn(1, 4096)
        createBitmap(w, h).also { bmp ->
            bmp.eraseColor(Color.WHITE)
            page.render(bmp, null, null, PdfRenderer.Page.RENDER_MODE_FOR_DISPLAY)
        }
    }

    @Synchronized
    fun close() {
        runCatching { renderer.close() }
        runCatching { fd.close() }
    }

    companion object {
        fun open(file: File): PdfDoc {
            val fd = ParcelFileDescriptor.open(file, ParcelFileDescriptor.MODE_READ_ONLY)
            return try {
                PdfDoc(file, fd, PdfRenderer(fd))
            } catch (e: Exception) {
                fd.close()
                throw e
            }
        }
    }
}

/** The PDF in the app's private cache (`cache/documents/`, see `res/xml/file_paths.xml`); one at a time. */
private fun cacheCopy(context: Context, bytes: ByteArray): File {
    val dir = File(context.cacheDir, "documents").apply { mkdirs() }
    dir.listFiles()?.forEach { it.delete() }
    return File(dir, "document.pdf").apply { writeBytes(bytes) }
}

/**
 * «Apri con…»: the cached PDF to an external viewer (read access to the chosen
 * app only). The page goes in an extra `page`, best-effort: most viewers ignore it.
 */
private fun openWith(context: Context, file: File, title: String, page: Int) {
    runCatching {
        val uri = FileProvider.getUriForFile(context, context.packageName + ".files", file)
        val view = Intent(Intent.ACTION_VIEW).apply {
            setDataAndType(uri, "application/pdf")
            putExtra("page", page)
            clipData = ClipData.newRawUri(title, uri)
            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
        }
        context.startActivity(Intent.createChooser(view, title)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_GRANT_READ_URI_PERMISSION))
    }
}

/**
 * The same PdfRenderer behind the common PDF screen ([io.github.enricof64.eri.chatui.sources.PdfPageScreen]): the mail card's PDF
 * attachment and a PDF sent in the chat. One document is kept open (the last bytes asked for) in its own cache file.
 */
class AndroidPdfPlatform(private val context: Context) : io.github.enricof64.eri.chatui.sources.PdfPlatform {
    private var held: Pair<ByteArray, PdfDoc?>? = null

    @Synchronized
    private fun docFor(bytes: ByteArray): PdfDoc? {
        held?.let { (b, d) -> if (b === bytes) return d; d?.close() }
        val dir = File(context.cacheDir, "pdf-inapp").apply { mkdirs() }
        dir.listFiles()?.forEach { it.delete() }
        val d = runCatching { PdfDoc.open(File(dir, "attachment.pdf").apply { writeBytes(bytes) }) }.getOrNull()
        held = bytes to d
        return d
    }

    override fun pageCount(bytes: ByteArray): Int? = docFor(bytes)?.pageCount?.takeIf { it > 0 }

    @Composable
    override fun Page(bytes: ByteArray, index: Int, modifier: Modifier) {
        val widthPx = with(LocalDensity.current) { LocalConfiguration.current.screenWidthDp.dp.roundToPx() }
        val bmp by produceState<Bitmap?>(null, bytes, index, widthPx) {
            value = withContext(Dispatchers.IO) { runCatching { docFor(bytes)?.render(index, widthPx) }.getOrNull() }
        }
        Column(modifier.verticalScroll(rememberScrollState()), horizontalAlignment = Alignment.CenterHorizontally) {
            val b = bmp
            if (b == null) CircularProgressIndicator(Modifier.padding(Space.lg))
            else Image(b.asImageBitmap(), contentDescription = null, contentScale = ContentScale.FillWidth, modifier = Modifier.fillMaxWidth())
        }
    }
}
