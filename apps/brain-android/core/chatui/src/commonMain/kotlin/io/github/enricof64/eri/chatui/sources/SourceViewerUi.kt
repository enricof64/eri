// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chatui.sources

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.KeyboardArrowLeft
import androidx.compose.material.icons.automirrored.rounded.KeyboardArrowRight
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.setValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.text.style.TextOverflow
import io.github.enricof64.eri.chat.conversation.PdfView
import io.github.enricof64.eri.chat.ui.SourcePreviewDialog
import io.github.enricof64.eri.chatui.resources.Res
import io.github.enricof64.eri.chatui.resources.sources_close
import io.github.enricof64.eri.chatui.resources.sources_pdf_next
import io.github.enricof64.eri.chatui.resources.sources_pdf_page_of
import io.github.enricof64.eri.chatui.resources.sources_pdf_prev
import io.github.enricof64.eri.chatui.resources.sources_pdf_unreadable
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource

/**
 * The cited Brain document of an answer (SPEC §153.3) and, over it, one page of its original PDF (SPEC §156). The document is
 * Android's [SourcePreviewDialog] (SPEC 614; it was a full-screen sheet of its own on iOS); the PDF page screen stays here
 * because the page is drawn by the platform ([PdfPlatform]). Nothing is drawn while no source is open. [pdf] null = no PDF button.
 */
@Composable
fun SourceViewerOverlay(model: SourceViewerModel, pdf: PdfPlatform?) {
    val state by model.state.collectAsState()
    val p = state.preview ?: return
    val c = BrainTheme.colors
    val uri = LocalUriHandler.current
    val v = state.pdf
    state.notice?.let { n -> LaunchedEffect(n) { kotlinx.coroutines.delay(5000); model.clearNotice() } }
    // the dialog is a window of its own: while the PDF page is up it steps aside, and it is back under the page's «×»
    if (v == null || pdf == null) {
        SourcePreviewDialog(p, onOpenLink = { link -> runCatching { uri.openUri(link) } }, onDismiss = model::close,
            onOpenPdf = if (pdf != null) model::openPdf else null, notice = state.notice)
    }
    if (v != null && pdf != null) {
        Box(Modifier.fillMaxSize().background(c.bg).windowInsetsPadding(WindowInsets.safeDrawing)) { PdfPageScreen(v, pdf, onClose = model::closePdf) }
    }
}

/** One PDF page with previous / next (also the mail card's and the iOS chat's PDF attachment viewer); the platform draws the page, this draws the bar and the page number. */
@Composable
fun PdfPageScreen(v: PdfView, pdf: PdfPlatform, onClose: () -> Unit) {
    val c = BrainTheme.colors
    val bytes = v.bytes
    val count = remember(bytes) { bytes?.let { pdf.pageCount(it) } }
    var index by remember(bytes) { mutableIntStateOf(0) }
    LaunchedEffect(bytes, count) { if (count != null) index = v.startIndex(count) }
    Column(Modifier.fillMaxSize().background(c.bg)) {
        Row(Modifier.fillMaxWidth().padding(start = Space.gutter), verticalAlignment = Alignment.CenterVertically) {
            Text(v.title, style = BrainType.cardTitle, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
            IconButton(onClick = onClose) { Icon(Icons.Rounded.Close, stringResource(Res.string.sources_close), tint = c.t2) }
        }
        HorizontalDivider(color = c.line)
        when {
            v.loading -> Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) { CircularProgressIndicator(color = c.t2) }
            bytes == null || count == null || count <= 0 ->
                Text(stringResource(Res.string.sources_pdf_unreadable), style = BrainType.body, color = c.t2, modifier = Modifier.padding(Space.gutter))
            else -> {
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically) {
                    IconButton(onClick = { index -= 1 }, enabled = index > 0) {
                        Icon(Icons.AutoMirrored.Rounded.KeyboardArrowLeft, stringResource(Res.string.sources_pdf_prev), tint = c.t1)
                    }
                    Text(stringResource(Res.string.sources_pdf_page_of, index + 1, count), style = BrainType.meta, color = c.t2)
                    IconButton(onClick = { index += 1 }, enabled = index < count - 1) {
                        Icon(Icons.AutoMirrored.Rounded.KeyboardArrowRight, stringResource(Res.string.sources_pdf_next), tint = c.t1)
                    }
                }
                pdf.Page(bytes, index.coerceIn(0, count - 1), Modifier.weight(1f).fillMaxWidth())
            }
        }
    }
}
