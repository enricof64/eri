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
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.KeyboardArrowLeft
import androidx.compose.material.icons.automirrored.rounded.KeyboardArrowRight
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.layout.onGloballyPositioned
import androidx.compose.ui.layout.positionInParent
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.TextLayoutResult
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.style.TextOverflow
import io.github.enricof64.eri.chat.conversation.ChatSources
import io.github.enricof64.eri.chat.conversation.PdfView
import io.github.enricof64.eri.chat.conversation.SourcePreview
import io.github.enricof64.eri.chatui.resources.Res
import io.github.enricof64.eri.chatui.resources.sources_at_passage
import io.github.enricof64.eri.chatui.resources.sources_at_quote
import io.github.enricof64.eri.chatui.resources.sources_close
import io.github.enricof64.eri.chatui.resources.sources_no_text
import io.github.enricof64.eri.chatui.resources.sources_open
import io.github.enricof64.eri.chatui.resources.sources_open_pdf
import io.github.enricof64.eri.chatui.resources.sources_open_pdf_at
import io.github.enricof64.eri.chatui.resources.sources_page
import io.github.enricof64.eri.chatui.resources.sources_pdf_next
import io.github.enricof64.eri.chatui.resources.sources_pdf_page_of
import io.github.enricof64.eri.chatui.resources.sources_pdf_prev
import io.github.enricof64.eri.chatui.resources.sources_pdf_unreadable
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource

/** The passage of [text] to mark (a range, -1 = none) and the line saying where it is; pure, so it is tested. */
internal object SourceViewerRules {
    fun hasHit(p: SourcePreview): Boolean = p.hitStart in 0 until p.text.length && p.hitEnd > p.hitStart
}

/**
 * The full-screen sheet of a cited Brain document (SPEC §153.3) and, over it, one page of its original PDF (SPEC §156). Drawn above
 * the chat by the host while a source is open; nothing otherwise. [pdf] null = the PDF button is not offered.
 */
@Composable
fun SourceViewerOverlay(model: SourceViewerModel, pdf: PdfPlatform?) {
    val state by model.state.collectAsState()
    val p = state.preview ?: return
    val c = BrainTheme.colors
    val uri = LocalUriHandler.current
    Box(Modifier.fillMaxSize().background(c.bg).windowInsetsPadding(WindowInsets.safeDrawing)) {
        Column(Modifier.fillMaxSize()) {
            Row(Modifier.fillMaxWidth().padding(start = Space.gutter), verticalAlignment = Alignment.CenterVertically) {
                Text(p.title.ifBlank { ChatSources.domain(p.source) }, style = BrainType.cardTitle, color = c.t1, maxLines = 2,
                    overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
                IconButton(onClick = model::close) { Icon(Icons.Rounded.Close, stringResource(Res.string.sources_close), tint = c.t2) }
            }
            HorizontalDivider(color = c.line)
            PreviewBody(p, pdf != null, onOpenPdf = model::openPdf, Modifier.weight(1f).fillMaxWidth())
            p.link?.let { link ->
                HorizontalDivider(color = c.line)
                TextButton(onClick = { runCatching { uri.openUri(link) } }, modifier = Modifier.padding(horizontal = Space.sm)) {
                    Text(stringResource(Res.string.sources_open), color = c.t1)
                }
            }
        }
        state.notice?.let { n ->
            Box(Modifier.align(Alignment.BottomCenter).padding(Space.lg).background(c.s2).padding(Space.md)) {
                Text(n, style = BrainType.bodySmall, color = c.t1, modifier = Modifier.fillMaxWidth())
            }
            LaunchedEffect(n) { kotlinx.coroutines.delay(5000); model.clearNotice() }
        }
        val v = state.pdf
        if (v != null && pdf != null) PdfPageScreen(v, pdf, onClose = model::closePdf)
    }
}

@Composable
private fun PreviewBody(p: SourcePreview, canPdf: Boolean, onOpenPdf: () -> Unit, modifier: Modifier) {
    val c = BrainTheme.colors
    val scroll = rememberScrollState()
    var layout by remember { mutableStateOf<TextLayoutResult?>(null) }
    var textTop by remember { mutableIntStateOf(0) }
    val hit = SourceViewerRules.hasHit(p)
    // SPEC §153.3: scrolled to the passage the answer used, a few lines above it
    LaunchedEffect(layout, p.hitStart) {
        val l = layout ?: return@LaunchedEffect
        if (!hit) return@LaunchedEffect
        val line = l.getLineForOffset(p.hitStart.coerceAtMost(p.text.length))
        scroll.scrollTo((textTop + l.getLineTop(line) - 48f).toInt().coerceAtLeast(0))
    }
    val mark = c.amberContainer
    val shown: AnnotatedString = remember(p.text, p.hitStart, p.hitEnd, mark) {
        buildAnnotatedString {
            append(p.text)
            if (hit) addStyle(SpanStyle(background = mark), p.hitStart, p.hitEnd.coerceAtMost(p.text.length))
        }
    }
    Column(modifier.verticalScroll(scroll).padding(Space.gutter)) {
        Text(ChatSources.domain(p.source), style = BrainType.meta, color = c.t3, modifier = Modifier.padding(bottom = Space.sm))
        if (hit || p.page != null) {
            val where = listOfNotNull(
                if (hit) stringResource(if (p.atQuote) Res.string.sources_at_quote else Res.string.sources_at_passage) else null,
                p.page?.let { stringResource(Res.string.sources_page, it) },
            ).joinToString(" · ")
            Text(where, style = BrainType.meta, color = c.t3, modifier = Modifier.padding(bottom = Space.sm))
        }
        // SPEC §156: the original PDF, opened in the app at the page of the passage
        if (!p.loading && p.fileUrl != null && canPdf) {
            TextButton(onClick = onOpenPdf, modifier = Modifier.padding(bottom = Space.sm)) {
                Text(p.page?.let { stringResource(Res.string.sources_open_pdf_at, it) } ?: stringResource(Res.string.sources_open_pdf), color = c.t1)
            }
        }
        when {
            p.loading -> CircularProgressIndicator(Modifier.padding(Space.lg), color = c.t2)
            p.text.isNotBlank() -> SelectionContainer {
                Text(shown, style = BrainType.bodySmall, color = c.t1, onTextLayout = { layout = it },
                    modifier = Modifier.onGloballyPositioned { textTop = it.positionInParent().y.toInt() })
            }
            else -> Text(stringResource(Res.string.sources_no_text), style = BrainType.body, color = c.t2)
        }
    }
}

/** One PDF page with previous / next; the platform draws the page, this draws the bar and the page number. */
@Composable
private fun PdfPageScreen(v: PdfView, pdf: PdfPlatform, onClose: () -> Unit) {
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
