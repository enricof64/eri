// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui.scan

import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Matrix
import android.media.ExifInterface
import io.github.enricof64.eri.scanengine.AutoPick
import io.github.enricof64.eri.scanengine.FilterPixels
import io.github.enricof64.eri.scanengine.ScanPipeline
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

    /** Size in pixels of the upright photo after [quarterTurns] clockwise turns (the full-size photo, read from its header only); null if unreadable. */
    fun photoSize(path: String, quarterTurns: Int): androidx.compose.ui.unit.IntSize? {
        val b = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeFile(path, b)
        if (b.outWidth <= 0 || b.outHeight <= 0) return null
        val deg = (exifDegrees(path) + 90 * (((quarterTurns % 4) + 4) % 4)) % 360
        return if (deg == 90 || deg == 270) androidx.compose.ui.unit.IntSize(b.outHeight, b.outWidth) else androidx.compose.ui.unit.IntSize(b.outWidth, b.outHeight)
    }

    fun toPixels(b: Bitmap): PixelImage {
        val px = IntArray(b.width * b.height)
        b.getPixels(px, 0, b.width, 0, 0, b.width, b.height)
        return PixelImage(b.width, b.height, px)
    }

    fun toBitmap(p: PixelImage): Bitmap = Bitmap.createBitmap(p.argb, p.width, p.height, Bitmap.Config.ARGB_8888)

    fun jpeg(b: Bitmap, quality: Int): ByteArray = ByteArrayOutputStream(b.byteCount / 8).also { b.compress(Bitmap.CompressFormat.JPEG, quality, it) }.toByteArray()

    /** Long side (at least) of the copy of a photo the corner search works on: the engine's own working size is 1000 px, with room for the refinement. */
    const val DETECT_SIDE = 1600

    /**
     * Finds the sheet in a photo on disk, with the engine's post-capture refinement, and says whether the result should be checked
     * by eye. [live] is the outline the camera had when the shutter fired (as fractions). The whole frame (slightly inset) when no
     * sheet is found. Works on a bounded copy of the photo, never the full-size picture.
     */
    fun detectPage(path: String, live: Quad? = null): PageDetection {
        val bmp = loadUpright(path, 0, DETECT_SIDE) ?: return PageDetection(Quad.fullFrame(0.03), true)
        return try { ScanEngine.detectPage(bmp, live) } finally { bmp.recycle() }
    }

    /** [detectPage] without the verdict: the corners only. */
    fun detectCorners(path: String): Quad = detectPage(path).quad

    /** The page as it will look: cropped, straightened to at most [maxSide] px, filtered. Null when the photo cannot be read. */
    fun render(photo: File, page: ScanPage, maxSide: Int): Bitmap? {
        val src = loadUpright(photo.absolutePath, page.quarterTurns, maxSide) ?: return null
        val px = toPixels(src); src.recycle()
        return renderPixels(PerspectiveWarp.warp(px, page.quad, maxSide), page.filter)
    }

    /**
     * The straightened page with its filter. Every filter but "Original" first turns the page level when the text runs more than half
     * a degree off (the engine's deskew), then: "Document" levels the light per colour channel (white balance and shadows) and
     * sharpens the text a little, "Auto" picks between that and black and white from how much of the page is ink, the others are the
     * plain-Kotlin looks of [ScanFilters].
     */
    fun renderPixels(warped: PixelImage, filter: ScanFilter): Bitmap {
        val flat = toBitmap(warped)
        if (filter == ScanFilter.ORIGINAL) return flat
        val level = runCatching { ScanPipeline.deskew(flat) }.getOrDefault(flat)
        if (level !== flat) flat.recycle()
        val img = toPixels(level)
        level.recycle()
        val out = ScanLook.apply(img, filter)
        return toBitmap(out)
    }
}

/**
 * The looks of the "Look" tab on a straightened, levelled page, without any `Bitmap`: what [ScanBitmaps.renderPixels] applies after the
 * deskew. Kept apart so the evaluation of the looks (`AutoFilterEvalTest`) scores exactly what the app produces.
 * "Document" levels the light per colour channel (white balance and shadows) and sharpens the text a little; "Auto" picks between that
 * and black and white from how much of the page is ink; the others are the plain-Kotlin looks of [ScanFilters].
 */
internal object ScanLook {
    fun apply(img: PixelImage, filter: ScanFilter): PixelImage {
        val effective = if (filter != ScanFilter.AUTO) filter
            else if (FilterPixels.pickAuto(img.argb) == AutoPick.BLACK_WHITE) ScanFilter.BLACK_WHITE else ScanFilter.ENHANCED
        return if (effective == ScanFilter.ENHANCED) PixelImage(img.width, img.height, FilterPixels.applyDocument(img.argb, img.width, img.height))
            else ScanFilters.apply(img, effective)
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
