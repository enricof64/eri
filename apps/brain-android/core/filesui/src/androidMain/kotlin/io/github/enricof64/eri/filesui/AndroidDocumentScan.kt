// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Matrix
import android.graphics.Paint
import android.graphics.pdf.PdfDocument
import android.media.ExifInterface
import java.io.File
import java.io.FileOutputStream

/**
 * "Scan document" without Google services: the repository does not use ML Kit or Play services (see `gradle/libs.versions.toml`), and Android has
 * no system scanner intent. A page is a photo taken by the phone's own camera app (no CAMERA permission needed); the pages become ONE PDF
 * here, upright (EXIF), each page scaled so its long side is at most [MAX_SIDE] px, on an A4-wide page. There is no edge detection or
 * perspective correction (see docs/dev/eri-files-app.md, "Scanning").
 */
internal object AndroidDocumentScan {
    const val MAX_SIDE = 1654
    private const val THUMB_SIDE = 256
    private const val PAGE_WIDTH_PT = 595

    fun pageFile(context: Context, n: Int): File = File(File(context.cacheDir, "eri-files/scan").also { it.mkdirs() }, "page-$n.jpg")

    fun clear(context: Context) { File(context.cacheDir, "eri-files/scan").deleteRecursively() }

    /** Pure: the sample size that brings the long side of a [w] x [h] picture to at most [max] px (a power of two, as BitmapFactory wants). */
    fun sampleSize(w: Int, h: Int, max: Int = MAX_SIDE): Int {
        var s = 1
        while (maxOf(w, h) / (s * 2) >= max) s *= 2
        return s
    }

    /** Pure: the size of a page of the PDF, in points, for a picture of [w] x [h] px. */
    fun pageSize(w: Int, h: Int): Pair<Int, Int> = PAGE_WIDTH_PT to (PAGE_WIDTH_PT * h.toDouble() / w).toInt().coerceAtLeast(1)

    private fun load(path: String): Bitmap? {
        val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeFile(path, bounds)
        if (bounds.outWidth <= 0) return null
        val bmp = BitmapFactory.decodeFile(path, BitmapFactory.Options().apply { inSampleSize = sampleSize(bounds.outWidth, bounds.outHeight) }) ?: return null
        val deg = when (runCatching { ExifInterface(path).getAttributeInt(ExifInterface.TAG_ORIENTATION, ExifInterface.ORIENTATION_NORMAL) }.getOrDefault(1)) {
            ExifInterface.ORIENTATION_ROTATE_90 -> 90f
            ExifInterface.ORIENTATION_ROTATE_180 -> 180f
            ExifInterface.ORIENTATION_ROTATE_270 -> 270f
            else -> 0f
        }
        if (deg == 0f) return bmp
        return Bitmap.createBitmap(bmp, 0, 0, bmp.width, bmp.height, Matrix().apply { postRotate(deg) }, true).also { if (it !== bmp) bmp.recycle() }
    }

    /** A small upright preview (long side about [THUMB_SIDE] px) of a captured page, for the page strip; null when unreadable. */
    fun thumbnail(path: String): Bitmap? {
        val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeFile(path, bounds)
        if (bounds.outWidth <= 0) return null
        return BitmapFactory.decodeFile(path, BitmapFactory.Options().apply { inSampleSize = sampleSize(bounds.outWidth, bounds.outHeight, THUMB_SIDE) })
    }

    /** Writes [pages] (JPEG files) as one PDF at [out]. False when no page could be read. */
    fun writePdf(pages: List<String>, out: File): Boolean {
        val doc = PdfDocument()
        var n = 0
        try {
            for (p in pages) {
                val bmp = load(p) ?: continue
                val (w, h) = pageSize(bmp.width, bmp.height)
                val page = doc.startPage(PdfDocument.PageInfo.Builder(w, h, ++n).create())
                page.canvas.drawBitmap(bmp, null, android.graphics.Rect(0, 0, w, h), Paint(Paint.FILTER_BITMAP_FLAG))
                doc.finishPage(page)
                bmp.recycle()
            }
            if (n == 0) return false
            FileOutputStream(out).use { doc.writeTo(it) }
            return true
        } finally {
            doc.close()
        }
    }
}
