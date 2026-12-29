// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui.scan

import android.graphics.Bitmap
import io.github.enricof64.eri.scanengine.CaptureRefine
import io.github.enricof64.eri.scanengine.ScanPipeline
import org.opencv.android.OpenCVLoader

/** A page's corners as the engine found them, and whether the person should look at them before trusting the crop. */
internal data class PageDetection(val quad: Quad, val needsCheck: Boolean)

/**
 * The OpenCV detector (`:core:scanengine`, Canny v19) behind [DocumentDetector]. The native library is loaded on first use; when it
 * cannot be (an emulator without the arm64 libraries, a damaged install) [available] is false and the screens use
 * [SobelDocumentDetector] instead. Nothing here touches the network.
 */
internal object OpenCvDocumentDetector : DocumentDetector {
    override val name: String get() = "opencv-canny-v19"

    /** True when the native library loads on this phone. Checked once. */
    val available: Boolean by lazy { try { OpenCVLoader.initLocal() } catch (_: Throwable) { false } }

    override fun detect(frame: PixelImage): Quad? = detectBitmap(ScanBitmaps.toBitmap(frame))

    /** Detects on a bitmap the caller keeps (it is not recycled here). */
    fun detectBitmap(bmp: Bitmap): Quad? = ScanPipeline.detectQuad(bmp)?.let { fractions(it, bmp.width, bmp.height) }

    /** Pixel-space corners (x0, y0, ... TL, TR, BR, BL) as fractions of a [w] x [h] frame, clamped into the picture. */
    fun fractions(q: FloatArray, w: Int, h: Int): Quad = Quad(
        Pt(q[0].toDouble() / w, q[1].toDouble() / h), Pt(q[2].toDouble() / w, q[3].toDouble() / h),
        Pt(q[4].toDouble() / w, q[5].toDouble() / h), Pt(q[6].toDouble() / w, q[7].toDouble() / h),
    ).clamped()

    fun pixels(q: Quad, w: Int, h: Int): FloatArray = FloatArray(8) { i ->
        val p = q.points[i / 2]
        ((if (i % 2 == 0) p.x * w else p.y * h)).toFloat()
    }
}

/** What the screens call. Picks the OpenCV engine when it is there and falls back, call by call, to the pure-Kotlin detector. */
internal object ScanEngine {
    /** The detector in use: OpenCV with the pure one behind it, or the pure one alone. */
    val detector: DocumentDetector by lazy {
        val d = if (OpenCvDocumentDetector.available) FallbackDocumentDetector(OpenCvDocumentDetector, SobelDocumentDetector) else SobelDocumentDetector
        DocumentDetectors.install(d)
        d
    }

    /** A live preview frame (any size, colour): the outline of the sheet as fractions, or null. Never throws. */
    fun detectLive(frame: Bitmap): Quad? {
        if (OpenCvDocumentDetector.available) {
            try { return OpenCvDocumentDetector.detectBitmap(frame) } catch (_: Throwable) { /* fall through to the pure detector */ }
        }
        return runCatching { SobelDocumentDetector.detect(ScanBitmaps.toPixels(frame)) }.getOrNull()
    }

    /**
     * The slower, more accurate pass on a still: a fresh detection on the bounded photo, a second try at half scale when the first
     * looks implausible, sub-pixel polish, and the plausibility gate. [live] is the outline the camera had when the shutter fired.
     * With no native engine this is the pure detector alone and every page not found is flagged for a look.
     */
    fun detectPage(photo: Bitmap, live: Quad?): PageDetection {
        if (OpenCvDocumentDetector.available) {
            val r = runCatching {
                CaptureRefine.refine(photo, live?.let { OpenCvDocumentDetector.pixels(it, photo.width, photo.height) })
            }.getOrNull()
            val q = r?.quad
            if (q != null) return PageDetection(OpenCvDocumentDetector.fractions(q, photo.width, photo.height), r.needsCheck)
            return PageDetection(live ?: Quad.fullFrame(0.03), true)
        }
        val found = runCatching { SobelDocumentDetector.detect(ScanBitmaps.toPixels(photo)) }.getOrNull()
        return if (found != null) PageDetection(found, false) else PageDetection(live ?: Quad.fullFrame(0.03), true)
    }
}
