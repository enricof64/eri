// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.desktopfiles

import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.toComposeImageBitmap
import io.github.enricof64.eri.filesui.PdfDocument
import io.github.enricof64.eri.filesui.PdfEngine
import io.github.enricof64.eri.filesui.PdfFailure
import io.github.enricof64.eri.filesui.PdfOpenResult
import java.io.File
import java.util.concurrent.atomic.AtomicBoolean
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.withContext
import org.apache.pdfbox.Loader
import org.apache.pdfbox.pdmodel.PDDocument
import org.apache.pdfbox.pdmodel.encryption.InvalidPasswordException
import org.apache.pdfbox.rendering.ImageType
import org.apache.pdfbox.rendering.PDFRenderer

/**
 * The PDF engine of the Mac app: Apache PDFBox (Apache-2.0, pure Java) draws the pages of a LOCAL file, so the shared viewer
 * ([io.github.enricof64.eri.filesui.PdfPagesView]) works here as on the phones. It has no text layer API wired to the viewer's search
 * (`canSearch` stays false). Renders queue on a lock (PDFBox documents are not thread safe); [PdfDocument.close] waits for the page in hand.
 */
object MacPdfEngine : PdfEngine {
    override fun open(path: String): PdfOpenResult {
        val doc: PDDocument = try {
            Loader.loadPDF(File(path))
        } catch (e: InvalidPasswordException) {
            return PdfOpenResult.Failed(PdfFailure.PASSWORD)
        } catch (e: Exception) {
            return PdfOpenResult.Failed(PdfFailure.DAMAGED)
        } catch (e: OutOfMemoryError) {
            return PdfOpenResult.Failed(PdfFailure.DAMAGED)
        }
        val count = try { doc.numberOfPages } catch (e: Exception) { runCatching { doc.close() }; return PdfOpenResult.Failed(PdfFailure.DAMAGED) }
        return PdfOpenResult.Opened(object : PdfDocument {
            private val lock = Mutex()
            private val closing = AtomicBoolean(false)
            private val closed = AtomicBoolean(false)
            private val renderer = PDFRenderer(doc)
            override val pageCount = count

            private fun finish() { if (closed.compareAndSet(false, true)) runCatching { doc.close() } }

            override suspend fun render(index: Int, widthPx: Int): ImageBitmap {
                require(index in 0 until count) { "no such page" }
                lock.lock()
                try {
                    check(!closing.get()) { "the document is closed" }
                    return withContext(Dispatchers.Default) { draw(renderer, doc, index, widthPx).toComposeImageBitmap() }
                } finally {
                    lock.unlock()
                    // close() may have come while the page was drawn: the last one out closes
                    if (closing.get() && lock.tryLock()) { try { finish() } finally { lock.unlock() } }
                }
            }

            override fun close() {
                closing.set(true)
                if (lock.tryLock()) { try { finish() } finally { lock.unlock() } }
            }
        })
    }

    /** The page drawn [widthPx] wide on white; the height follows the visible box, turned pages included. */
    internal fun draw(renderer: PDFRenderer, doc: PDDocument, index: Int, widthPx: Int): java.awt.image.BufferedImage {
        val page = doc.getPage(index)
        val box = page.cropBox
        val turned = page.rotation % 180 != 0
        val pts = (if (turned) box.height else box.width).takeIf { it > 0f } ?: 595f
        return renderer.renderImage(index, widthPx.coerceAtLeast(1) / pts, ImageType.RGB)
    }

    /** Whether [path] opens and has pages, and the first page at [widthPx] for a list row; null otherwise. */
    suspend fun firstPage(path: String, widthPx: Int): ImageBitmap? = withContext(Dispatchers.Default) {
        when (val r = open(path)) {
            is PdfOpenResult.Failed -> null
            is PdfOpenResult.Opened -> try { if (r.doc.pageCount > 0) r.doc.render(0, widthPx) else null } finally { r.doc.close() }
        }
    }
}
