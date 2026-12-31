// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import androidx.compose.ui.graphics.ImageBitmap
import kotlinx.cinterop.ExperimentalForeignApi
import kotlinx.cinterop.useContents
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import platform.CoreGraphics.CGSizeMake
import platform.Foundation.NSCaseInsensitiveSearch
import platform.Foundation.NSDiacriticInsensitiveSearch
import platform.Foundation.NSURL
import platform.PDFKit.PDFDocument
import platform.PDFKit.PDFPage
import platform.PDFKit.PDFSelection
import platform.PDFKit.kPDFDisplayBoxMediaBox

/**
 * The platform renderer of the iOS app behind [PdfEngine]: PDFKit (no dependency, nothing added to the app). The same level as
 * Android's `PdfRenderer`: pages as pictures, no selection; search through `findString` (spec 1016). A damaged file or an
 * encrypted one that is still locked opens as PdfOpenResult.Failed, so the screen shows the details card.
 */
@OptIn(ExperimentalForeignApi::class)
object IosPdfEngine : PdfEngine {
    override fun open(path: String): PdfOpenResult {
        // `initWithURL:` answers nil for a missing or unreadable file, which Kotlin/Native turns into a NullPointerException
        val doc = runCatching { PDFDocument(uRL = NSURL.fileURLWithPath(path)) }.getOrNull() ?: return PdfOpenResult.Failed(PdfFailure.DAMAGED)
        if (doc.isLocked()) return PdfOpenResult.Failed(PdfFailure.PASSWORD)
        if (doc.pageCount.toInt() <= 0) return PdfOpenResult.Failed(PdfFailure.NO_PAGES)
        return PdfOpenResult.Opened(object : PdfDocument {
            private val lock = Mutex()
            override val pageCount get() = doc.pageCount.toInt()
            override suspend fun render(index: Int, widthPx: Int): ImageBitmap = lock.withLock {
                withContext(Dispatchers.Default) {
                    val page = doc.pageAtIndex(index.toULong()) ?: error("no page $index")
                    // the media box in points; a page turned by 90 or 270 degrees shows with its sides swapped
                    var (w, h) = page.boundsForBox(kPDFDisplayBoxMediaBox).useContents { size.width to size.height }
                    if (page.rotation % 180L != 0L) { val t = w; w = h; h = t }
                    if (w <= 0.0 || h <= 0.0) error("empty page")
                    val target = widthPx.coerceIn(1, 4096).toDouble()
                    val img = page.thumbnailOfSize(CGSizeMake(target, target * h / w), kPDFDisplayBoxMediaBox)
                    IosFiles.toBitmap(img, maxSide = 4096.0, whiteBackground = true) ?: error("cannot draw page $index")
                }
            }
            override val canSearch get() = true
            /** PDFKit's own text search (case and accent blind), one entry per match. A scan without a text layer finds nothing. Same lock as [render]: PDFDocument is not thread safe. */
            override suspend fun search(query: String, limit: Int): List<Int> = lock.withLock {
                withContext(Dispatchers.Default) {
                    val out = ArrayList<Int>()
                    for (m in doc.findString(query, NSCaseInsensitiveSearch or NSDiacriticInsensitiveSearch)) {
                        val page = (m as? PDFSelection)?.pages?.firstOrNull() as? PDFPage ?: continue
                        out += doc.indexForPage(page).toInt()
                        if (out.size >= limit) break
                    }
                    out.sorted()
                }
            }
            override fun close() = Unit
        })
    }
}
