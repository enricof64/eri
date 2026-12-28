// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui.scan

import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Matrix
import android.media.ExifInterface
import java.io.ByteArrayOutputStream
import java.io.File

/** Bitmap plumbing for the scanner: decoding upright at a bounded size, bridging to the pure [PixelImage], JPEG encoding. */
internal object ScanBitmaps {
    /** The largest power-of-two shrink that keeps the long side at least [minSide] (1 when the photo is already smaller). */
    fun sampleFor(w: Int, h: Int, minSide: Int): Int {
        var s = 1
        while (maxOf(w, h) / (s * 2) >= minSide) s *= 2
        return s
    }

    private fun exifDegrees(path: String): Int =
        when (runCatching { ExifInterface(path).getAttributeInt(ExifInterface.TAG_ORIENTATION, ExifInterface.ORIENTATION_NORMAL) }.getOrDefault(1)) {
            ExifInterface.ORIENTATION_ROTATE_90 -> 90
            ExifInterface.ORIENTATION_ROTATE_180 -> 180
            ExifInterface.ORIENTATION_ROTATE_270 -> 270
            else -> 0
        }

    /** The photo upright (EXIF) and turned by [quarterTurns] clockwise, shrunk so the long side is [minSide]..2x[minSide]; null if unreadable. */
    fun loadUpright(path: String, quarterTurns: Int, minSide: Int): Bitmap? {
        val b = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeFile(path, b)
        if (b.outWidth <= 0 || b.outHeight <= 0) return null
        val bmp = BitmapFactory.decodeFile(path, BitmapFactory.Options().apply { inSampleSize = sampleFor(b.outWidth, b.outHeight, minSide) }) ?: return null
        val deg = (exifDegrees(path) + 90 * (((quarterTurns % 4) + 4) % 4)) % 360
        if (deg == 0) return bmp
        return Bitmap.createBitmap(bmp, 0, 0, bmp.width, bmp.height, Matrix().apply { postRotate(deg.toFloat()) }, true).also { if (it !== bmp) bmp.recycle() }
    }

    fun toPixels(b: Bitmap): PixelImage {
        val px = IntArray(b.width * b.height)
        b.getPixels(px, 0, b.width, 0, 0, b.width, b.height)
        return PixelImage(b.width, b.height, px)
    }

    fun toBitmap(p: PixelImage): Bitmap = Bitmap.createBitmap(p.argb, p.width, p.height, Bitmap.Config.ARGB_8888)

    fun jpeg(b: Bitmap, quality: Int): ByteArray = ByteArrayOutputStream(b.byteCount / 8).also { b.compress(Bitmap.CompressFormat.JPEG, quality, it) }.toByteArray()

    /** Finds the sheet in a photo on disk; the whole frame (slightly inset) when no sheet is found. Detected on a small copy. */
    fun detectCorners(path: String): Quad {
        val bmp = loadUpright(path, 0, 480) ?: return Quad.fullFrame(0.03)
        val q = DocumentDetector.detect(toPixels(bmp).toGray())
        bmp.recycle()
        return q ?: Quad.fullFrame(0.03)
    }

    /** The page as it will look: cropped, straightened to at most [maxSide] px, filtered. Null when the photo cannot be read. */
    fun render(photo: File, page: ScanPage, maxSide: Int): Bitmap? {
        val src = loadUpright(photo.absolutePath, page.quarterTurns, maxSide) ?: return null
        val px = toPixels(src); src.recycle()
        val out = ScanFilters.apply(PerspectiveWarp.warp(px, page.quad, maxSide), page.filter)
        return toBitmap(out)
    }
}

/** Writes the pages as one PDF. */
internal object ScanExport {
    fun writePdf(store: ScanStore, session: ScanSession, quality: ScanQuality, out: File): Boolean {
        val parts = ArrayList<PdfJpegPage>()
        for (p in session.pages) {
            val bmp = ScanBitmaps.render(store.file(p), p, quality.maxSide) ?: continue
            parts.add(PdfJpegPage(ScanBitmaps.jpeg(bmp, quality.jpegQuality), bmp.width, bmp.height))
            bmp.recycle()
        }
        if (parts.isEmpty()) return false
        out.writeBytes(ScanPdf.build(parts))
        return true
    }
}
