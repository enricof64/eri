// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chatui.sources

import androidx.compose.runtime.Composable
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.Modifier
import io.github.enricof64.eri.chat.conversation.ChatSources
import io.github.enricof64.eri.chat.conversation.PdfView
import io.github.enricof64.eri.chat.conversation.SourceAction
import io.github.enricof64.eri.chat.conversation.SourcePreview
import io.github.enricof64.eri.chatui.ChatBackend
import io.github.enricof64.eri.shared.history.ChatSource
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

/** What the viewer shows: the cited document, and over it the original PDF; [notice] is one line when something failed. */
data class SourceViewerState(val preview: SourcePreview? = null, val pdf: PdfView? = null, val notice: String? = null)

/**
 * The cited Brain document of an answer (SPEC §37.1, §153.3) and its original PDF at the page of the passage (SPEC §156), for ERI Chat
 * on iOS: a port of the source part of Android's `ConversationViewModel` (`openSource`, `openPdf`). The pure rules are the shared
 * [ChatSources]; this class only drives the two backend calls and keeps the state. A plain class with its own [scope].
 */
class SourceViewerModel(
    private val scope: CoroutineScope,
    private val backend: ChatBackend,
    private val describe: (Throwable) -> String,
    /** «Could not open the source.» in the person's language. */
    private val unavailable: String,
) {
    private val _state = MutableStateFlow(SourceViewerState())
    val state: StateFlow<SourceViewerState> = _state.asStateFlow()
    private var previewJob: Job? = null
    private var pdfJob: Job? = null

    /** A Brain document chip was tapped: fetched and shown; a failure with an app link in hand leaves the link as the way out. */
    fun open(s: ChatSource) {
        val a = ChatSources.action(s) as? SourceAction.OpenDocument ?: return
        previewJob?.cancel()
        closePdf()
        val first = SourcePreview(s)
        _state.value = SourceViewerState(preview = first)
        previewJob = scope.launch {
            try {
                val d = backend.document(a.docId, a.userId)
                val at = ChatSources.locate(d, s)
                _state.update { cur ->
                    if (cur.preview?.source != s) cur else cur.copy(preview = cur.preview.copy(
                        loading = false,
                        title = d.title?.ifBlank { null } ?: s.title,
                        text = at.text,
                        link = cur.preview.link ?: d.link?.takeIf { ChatSources.isWebUrl(it) },
                        hitStart = at.hitStart, hitEnd = at.hitEnd, atQuote = at.atQuote,
                        page = ChatSources.effectivePage(s, at),
                        fileUrl = ChatSources.fileUrl(d.fileUrl),
                    ))
                }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                // the sheet stays open with the way out and the reason, rather than vanishing
                _state.update { cur -> if (cur.preview?.source == s) cur.copy(preview = cur.preview.copy(loading = false), notice = unavailable.ifBlank { describe(e) }) else cur }
            }
        }
    }

    /** «Open the PDF at page N»: the original file is downloaded (token in the header) and shown at the page of the passage. */
    fun openPdf() {
        val p = _state.value.preview ?: return
        val url = p.fileUrl ?: return
        pdfJob?.cancel()
        val title = p.title.ifBlank { p.source.title }
        _state.update { it.copy(pdf = PdfView(title, p.page), notice = null) }
        pdfJob = scope.launch {
            try {
                val bytes = backend.documentFile(url)
                if (bytes.size > PDF_MAX_BYTES) throw IllegalStateException("PDF too large")
                _state.update { cur -> if (cur.pdf == null) cur else cur.copy(pdf = PdfView(cur.pdf.title, cur.pdf.page, loading = false, bytes = bytes)) }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _state.update { it.copy(pdf = null, notice = describe(e)) }
            }
        }
    }

    fun closePdf() {
        pdfJob?.cancel()
        _state.update { it.copy(pdf = null) }
    }

    fun close() {
        previewJob?.cancel()
        pdfJob?.cancel()
        _state.value = SourceViewerState()
    }

    fun clearNotice() = _state.update { it.copy(notice = null) }

    companion object {
        /** Same ceiling as Android: a larger file is refused with a notice, the text preview stays. */
        const val PDF_MAX_BYTES = 50 * 1024 * 1024
    }
}

/**
 * The platform's PDF drawing (iOS: PDFKit in `:app-ios-chat`). One page at a time, so the common screen owns the controls and the
 * page number; null on a host that cannot draw one (the button is then not offered).
 */
interface PdfPlatform {
    /** The number of pages of [bytes], null when the file is not a readable PDF. Cheap; called once per file. */
    fun pageCount(bytes: ByteArray): Int?

    /** Page [index] (0-based) of [bytes], filling [modifier]. */
    @Composable
    fun Page(bytes: ByteArray, index: Int, modifier: Modifier)
}

/** What a Brain-document chip calls: the viewer of this screen; null (the default) = the chip stays a link or a label. */
fun interface SourceOpener {
    fun open(source: ChatSource)
}

val LocalSourceOpener = staticCompositionLocalOf<SourceOpener?> { null }

/** The host's PDF page drawer (Android: PdfRenderer, iOS: PDFKit); null = a PDF cannot be drawn in the app and callers fall back. */
val LocalPdfPlatform = staticCompositionLocalOf<PdfPlatform?> { null }
